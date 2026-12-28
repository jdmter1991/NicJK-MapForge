"""Can a compiled map be walked on? The brushes of the .bsp, a player's box and the game's own way of moving a box along a line:
player starts inside a wall or over nothing, bot routes that run into walls, over gaps and up slopes that nobody can climb, and
walls that stop a player but no shot. It stands beside the test in the game, it does not replace it: doors, lifts and the shared
collision of NicJK (.tcol, .theight) are not in it."""
import collections
import struct

import numpy as np

from . import nav

MINS, MAXS = np.array([-15.0, -15.0, -24.0]), np.array([15.0, 15.0, 40.0])
SOLID, CLIP = 0x1, 0x10 | 0x1000            # what stops everything; what stops a player beside it (player clip, terrain)
EPS, STEP, WALKABLE = 0.125, 18.0, 0.7
START_UP = 9.0                              # the game puts a player that far above the start
FALL = 512.0
CELL = 512.0


class Brushes:
    """The world's brushes with a coarse grid over them."""

    def __init__(self, path):
        with open(path, "rb") as f:
            h = f.read(152)
            if h[:4] != b"RBSP":
                raise ValueError("%s is not a Jedi Academy .bsp" % path)

            def lump(i, dtype, columns):
                o, n = struct.unpack_from("<2i", h, 8 + 8 * i)
                f.seek(o)
                d = f.read(n - n % (4 * columns))
                return np.frombuffer(d, dtype).reshape(-1, columns)
            shaders, planes = lump(1, "<i4", 18), lump(2, "<f4", 4).astype(np.float64)
            models, brushes, sides = lump(7, "<i4", 10), lump(8, "<i4", 3), lump(9, "<i4", 3)
        first, n = (int(models[0][8]), int(models[0][9])) if len(models) else (0, len(brushes))
        b = brushes[first:first + n]
        what = shaders[b[:, 2], 17] if len(b) and len(shaders) else np.zeros(0, int)
        b, self.what = b[(b[:, 1] >= 6) & ((what & (SOLID | CLIP)) != 0)], what[(b[:, 1] >= 6) & ((what & (SOLID | CLIP)) != 0)]
        self.first, self.count = b[:, 0].astype(np.int64), b[:, 1].astype(np.int64)
        self.normal, self.dist = planes[sides[:, 0], :3], planes[sides[:, 0], 3]
        # (the first six sides of a brush are its box: -x +x -y +y -z +z)
        d = np.stack([self.dist[self.first + i] for i in range(6)], 1) if len(b) else np.zeros((0, 6))
        self.lo, self.hi = -d[:, 0::2], d[:, 1::2]
        self.grid, self.wide = collections.defaultdict(list), []
        a, z = np.floor(self.lo[:, :2] / CELL).astype(int), np.floor(self.hi[:, :2] / CELL).astype(int)
        for i in range(len(b)):
            if (z[i] - a[i] + 1).prod() > 64:
                self.wide.append(i)
                continue
            for x in range(a[i][0], z[i][0] + 1):
                for y in range(a[i][1], z[i][1] + 1):
                    self.grid[x, y].append(i)

    def __len__(self):
        return len(self.first)

    def near(self, lo, hi, mask):
        a, z = np.floor(lo[:2] / CELL).astype(int), np.floor(hi[:2] / CELL).astype(int)
        c = set(self.wide)
        for x in range(a[0], z[0] + 1):
            for y in range(a[1], z[1] + 1):
                c.update(self.grid.get((x, y), ()))
        c = np.fromiter(c, np.int64, len(c))
        return c[((self.what[c] & mask) != 0) & (self.lo[c] <= hi).all(1) & (self.hi[c] >= lo).all(1)]

    def trace(self, a, b, mins=MINS, maxs=MAXS, mask=SOLID | CLIP):
        """A box moved from a to b. -> (how far, 0 to 1; the normal that stopped it; did it start inside something)"""
        a, b = np.asarray(a, np.float64), np.asarray(b, np.float64)
        c = self.near(np.minimum(a, b) + mins - 1, np.maximum(a, b) + maxs + 1, mask)
        if not len(c):
            return 1.0, None, False
        n = self.count[c]
        start = np.concatenate([[0], np.cumsum(n)[:-1]])
        s = np.repeat(self.first[c] - start, n) + np.arange(n.sum())
        N = self.normal[s]
        d = self.dist[s] - (np.where(N < 0, maxs, mins) * N).sum(1)
        d1, d2 = N @ a - d, N @ b - d
        past = np.logical_or.reduceat((d1 > 0) & ((d2 >= EPS) | (d2 >= d1)), start)
        out = np.logical_or.reduceat(d1 > 0, start)
        with np.errstate(divide="ignore", invalid="ignore"):
            move = d1 - d2
            enter = np.where((d1 > d2) & ~((d1 <= 0) & (d2 <= 0)), (d1 - EPS) / move, -1.0)
            leave = np.where((d1 <= d2) & ~((d1 <= 0) & (d2 <= 0)), (d1 + EPS) / move, 1.0)
        e, v = np.maximum.reduceat(enter, start), np.minimum.reduceat(leave, start)
        if (~past & ~out).any():
            return 0.0, None, True
        hit = ~past & (e < v) & (e > -1)
        if not hit.any():
            return 1.0, None, False
        i = np.flatnonzero(hit)[e[hit].argmin()]
        j = start[i] + enter[start[i]:start[i] + n[i]].argmax()
        return max(0.0, float(e[i])), N[j], False

    def stand(self, p, up=30.0, down=64.0):
        """Where a player stands who is put at p: his origin on the floor and its normal, or (None, "in_solid" or "without_floor").
        He is let in from a little above: on a slope the corner of his box is higher than the floor below its middle."""
        p = np.asarray(p, np.float64)
        for u in np.arange(1.0, up + 1, 7):
            q = p + [0, 0, u]
            f, normal, inside = self.trace(q, q - [0, 0, u + down])
            if not inside:
                return (None, "without_floor") if normal is None else (q - [0, 0, f * (u + down)], normal)
        return None, "in_solid"

    def walks(self, a, b):
        """'' when a player who stands at a gets to b on foot, else what stops him: "blocked" or "over_a_gap". Moved as the game moves
        him: up a step, forward, down again; along a wall that he meets."""
        at, b = np.array(a, np.float64), np.asarray(b, np.float64)
        for _ in range(int(np.linalg.norm(b[:2] - at[:2]) // 24) + 6):
            left = b[:2] - at[:2]
            far = np.linalg.norm(left)
            if far < 24:
                return "" if abs(at[2] - b[2]) < 64 else "over_a_gap"
            move = np.append(left / far * 24, 0.0)
            f, _, inside = self.trace(at, at + [0, 0, STEP])
            top = at + [0, 0, 0.0 if inside else f * STEP]
            f, wall, inside = self.trace(top, top + move)
            if inside:
                return "blocked"
            new = top + move * f
            if wall is not None:
                rest = move * (1 - f)
                g, _, _ = self.trace(new, new + rest - wall * (rest @ wall))
                new = new + (rest - wall * (rest @ wall)) * g
            if np.linalg.norm(new[:2] - at[:2]) < 1:
                return "blocked"
            f, floor, inside = self.trace(new, new - [0, 0, 2 * STEP + 64])
            if floor is None or inside:
                return "over_a_gap" if floor is None else "blocked"
            at = new - [0, 0, f * (2 * STEP + 64)]
        return "blocked"


def check(bsp, routes="", starts=(), most=50, links_most=1500):
    """The report of a compiled map: numbers, up to `most` places of each kind, and one line for people."""
    w = Brushes(bsp)
    if not len(w):
        return {"brushes": 0, "text": "", "note": "not checked: the .bsp has no brushes, the map's collision is in NicJK's own files"}
    places, count = collections.defaultdict(list), collections.Counter()

    def found(kind, *at, **more):
        count[kind] += 1
        if len(places[kind]) < most:
            places[kind].append(dict({"at": [[round(float(v), 1) for v in p] for p in at]}, **more))
    good = 0
    for o, _ in starts:
        p = np.array(o, np.float64) + [0, 0, START_UP]
        if w.trace(p, p)[2]:
            free = next((u for u in range(1, 65) if not w.trace(p + [0, 0, u], p + [0, 0, u])[2]), None)
            found("starts_in_solid", o, raise_by=free)
            continue
        f, normal, _ = w.trace(p, p - [0, 0, FALL])
        if normal is None:
            found("starts_without_floor", o)
        else:
            good += 1
            if normal[2] < WALKABLE:
                found("starts_on_a_slope", o)
    out = {"brushes": len(w), "starts": len(starts), "starts_good": good}
    if routes:
        pts, links = nav.read_wnt(routes)
        stands = []
        for p in pts:
            q, normal = w.stand(p)
            stands.append(q)
            if q is None:
                found("points_" + normal, p)
            elif normal[2] < WALKABLE:
                found("points_on_a_slope", p)
        walls, clips = 0, 0
        pairs = sorted({(min(a, b), max(a, b)) for a, b in links})
        looked = pairs[::max(1, -(-len(pairs) // links_most))]
        for a, b in looked:
            if stands[a] is not None and stands[b] is not None:
                why = w.walks(stands[a], stands[b]) and w.walks(stands[b], stands[a])
                if why:
                    found("links_" + why, pts[a], pts[b])
        over = MINS + [0, 0, STEP]
        for p in [q for q in stands if q is not None][::max(1, len(pts) // 200)]:
            for x, y in ((256, 0), (-256, 0), (0, 256), (0, -256)):
                q = p + [x, y, 0]
                f, normal, inside = w.trace(p, q, over)
                if inside or normal is None or abs(normal[2]) > 0.3:
                    continue
                walls += 1
                # (a shot flies on for more than a player's width behind the wall that stopped him)
                clips += (w.trace(p, q, np.zeros(3), np.zeros(3), SOLID)[0] - f) * 256 > 48
        out.update(points=len(pts), links=len(pairs), links_walked=len(looked), walls=walls, walls_for_players_only=int(clips))
    out.update({k: count[k] for k in ("starts_in_solid", "starts_without_floor", "starts_on_a_slope", "points_in_solid", "points_without_floor", "points_on_a_slope", "links_blocked", "links_over_a_gap")
                if k.startswith("starts") or routes})
    off, cut = count["points_in_solid"] + count["points_without_floor"], count["links_blocked"] + count["links_over_a_gap"]
    bad = [(count["starts_in_solid"], "%d of %d player starts are inside something" % (count["starts_in_solid"], len(starts))),
           (count["starts_without_floor"], "%d of %d player starts have no floor below them" % (count["starts_without_floor"], len(starts))),
           (off, "%d of %d route points are inside something or over nothing" % (off, out.get("points", 0))),
           (cut, "%d of %d route links cannot be walked" % (cut, out.get("links_walked", 0)))]
    out["places"] = dict(places)
    out["text"] = ", ".join(t for n, t in bad if n)
    return out
