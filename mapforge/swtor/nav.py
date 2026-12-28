"""Bot routes for a converted map, from the collision that players stand on: NicJK's shared files, else the .bsp's surfaces."""
import os
import re
import struct

import numpy as np


def _materials(d, off, n):
    out = []
    for i in range(n):
        name, content, surface = struct.unpack_from("<64s2I", d, off + 72 * i)
        out.append((name.split(b"\0")[0].decode("latin-1"), content, surface))
    return out


SOLID = 0x1 | 0x10          # solid, player clip


def read_theight(path):
    """The ground's triangles (n, 3, 3) of a .theight; cells with a hole left out."""
    with open(path, "rb") as f:
        d = f.read()
    magic, ver, nm, nt, nh, nb = struct.unpack_from("<4s5I", d, 0)
    if magic != b"THGT" or ver != 1:
        raise ValueError("%s is not a .theight of version 1" % path)
    o = 24 + 72 * nm
    heights = np.frombuffer(d, "<f4", nh, o + 76 * nt).astype(np.float64)
    holes = np.unpackbits(np.frombuffer(d, "u1", nb, o + 76 * nt + 4 * nh), bitorder="little")
    out = []
    for t in range(nt):
        v = struct.unpack_from("<3f2f2f2IIf2I", d, o + 76 * t)
        org, ax, ay, w, dep, _, _, first, hole = np.array(v[0:3]), np.array(v[3:5]), np.array(v[5:7]), v[7], v[8], v[9], v[10], v[11], v[12]
        i, j = np.meshgrid(np.arange(w), np.arange(dep), indexing="ij")
        p = np.empty((w, dep, 3))
        p[..., 0] = org[0] + ax[0] * i + ay[0] * j
        p[..., 1] = org[1] + ax[1] * i + ay[1] * j
        p[..., 2] = heights[first:first + w * dep].reshape(w, dep)
        a, b, c, e = p[:-1, :-1], p[1:, :-1], p[:-1, 1:], p[1:, 1:]
        tri = np.stack([np.stack([a, c, b], 2), np.stack([b, c, e], 2)], 2)          # (w-1, d-1, 2, 3, 3)
        keep = np.ones((w - 1, dep - 1), bool)
        if hole != 0xFFFFFFFF:
            keep = ~holes[hole * 8:hole * 8 + (w - 1) * (dep - 1)].astype(bool).reshape(w - 1, dep - 1)
        out.append(tri[keep].reshape(-1, 3, 3))
    return np.concatenate(out) if out else np.zeros((0, 3, 3))


def read_tcol(path):
    """Object collision placed in the world: triangles (n, 3, 3) and which of them the file calls floors."""
    with open(path, "rb") as f:
        d = f.read()
    magic, ver, nm, ns, nv, nt, npl = struct.unpack_from("<4s6I", d, 0)
    if magic != b"TCOL" or ver != 1:
        raise ValueError("%s is not a .tcol of version 1" % path)
    mats = _materials(d, 36, nm)
    o = 36 + 72 * nm
    shapes = np.frombuffer(d, "<u4", ns * 10, o).reshape(ns, 10)[:, :4]
    o += 40 * ns
    verts = np.frombuffer(d, "<f4", nv * 3, o).reshape(nv, 3).astype(np.float64)
    o += 12 * nv
    tr = np.frombuffer(d, np.dtype([("v", "<u4", 3), ("mat", "<u2"), ("flags", "<u2")]), nt, o)
    o += 16 * nt
    solid = np.array([bool(c & SOLID) for _, c, _ in mats] or [False])
    tris, floor = [], []
    for i in range(npl):
        s = struct.unpack_from("<I", d, o + 76 * i)[0]
        m = np.frombuffer(d, "<f4", 12, o + 76 * i + 4).reshape(3, 4).astype(np.float64)
        fv, _, ft, n = (int(x) for x in shapes[s])
        t = tr[ft:ft + n]
        t = t[solid[t["mat"]]]
        tris.append(verts[fv + t["v"].astype(np.int64)] @ m[:, :3].T + m[:, 3])
        floor.append((t["flags"] & 1).astype(bool))
    return (np.concatenate(tris), np.concatenate(floor)) if tris else (np.zeros((0, 3, 3)), np.zeros(0, bool))


def _up(tris):
    return np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])[:, 2]


def oriented(tris, floor):
    """The triangles wound so that a floor's normal points up. The whole set is turned or none of it: a ceiling stays one."""
    if len(tris) and floor.any() and np.median(_up(tris[floor])) < 0:
        tris = tris[:, ::-1]
    return tris


def shared_collision(base, name):
    """Collision triangles from maps/<name>.tcol and .theight, or None when the map has neither."""
    out = []
    g, c = (os.path.join(base, "maps", name + e) for e in (".theight", ".tcol"))
    if os.path.isfile(g):
        t = read_theight(g)
        out.append(oriented(t, np.ones(len(t), bool)))
    if os.path.isfile(c):
        out.append(oriented(*read_tcol(c)))
    out = [t for t in out if len(t)]
    return np.concatenate(out) if out else None


def bsp_triangles(path):
    """The drawn surfaces of a .bsp, wound like the shared collision. They bound the space of a base_ja map."""
    from ..quake.verify import read_ja_bsp
    shaders, tris, _, idx = read_ja_bsp(path)
    keep = np.array([not s.startswith("textures/skies") and "/sky" not in s for s in shaders] or [True])[idx]
    return tris[keep][:, ::-1]


def routes(tris, starts, out_path, log=print):
    """Write a .wnt. The generator's report comes back instead of lying beside the routes, where it would be packed."""
    from ..quake import botroutes
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    rep = botroutes.generate(tris, [], [], [list(o) for o, _ in starts], out_path, log=log)
    if os.path.exists(out_path + ".json"):
        os.remove(out_path + ".json")
    size = os.path.getsize(out_path)
    if size >= 524288:
        os.remove(out_path)
        raise ValueError("the bot routes take %d bytes: the game reads less than 524,288" % size)
    rep = {k: v for k, v in dict(rep).items() if isinstance(v, (int, float, str))}
    rep["bytes"] = size
    return rep


def read_wnt(path):
    """A route file: its points (n, 3) and the links that are walked, not jumped, as pairs."""
    pts, links = [], []
    with open(path, encoding="ascii") as f:
        for line in f:
            m = re.match(r"(\d+) \d+ [\d.]+ \(([-\d. ]+)\) \{ ([-\d ]*)\} [\d.]+", line)
            if not m:
                raise ValueError("not a route line: " + line[:80])
            pts.append([float(v) for v in m.group(2).split()])
            links += [(int(m.group(1)), int(n)) for n in m.group(3).split() if not n.endswith("-999")]
    return np.array(pts), links


def spread(pts, links, count):
    """`count` points far from each other on the largest group that is linked both ways."""
    both = set(links)
    adj = [[] for _ in pts]
    for a, b in links:
        if (b, a) in both:
            adj[a].append(b)
    group, best = np.full(len(pts), -1), []
    for s in range(len(pts)):
        if group[s] >= 0:
            continue
        group[s], todo, mine = s, [s], []
        while todo:
            u = todo.pop()
            mine.append(u)
            for v in adj[u]:
                if group[v] < 0:
                    group[v] = s
                    todo.append(v)
        if len(mine) > len(best):
            best = mine
    p = pts[sorted(best)]
    # (not on its rim: a point with few links stands at a wall or an edge)
    inner = [i for i in sorted(best) if len(adj[i]) >= 6]
    p = pts[inner] if len(inner) >= count else p
    take = [int(np.linalg.norm(p - p.mean(0), axis=1).argmin())]
    while len(take) < min(count, len(p)):
        d = np.min([np.linalg.norm(p - p[i], axis=1) for i in take], axis=0)
        take.append(int(d.argmax()))
    return p[take]
