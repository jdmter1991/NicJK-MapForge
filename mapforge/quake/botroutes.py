"""NicJK bot routes (botroutes/<map>.wnt) for converted Quake multiplayer maps.

Same file format and route rules as the Naboo generator (NicJK codemp/game/ai_wpnav.c LoadPathData): the bots
walk a chain of waypoints by index and take neighbour links that shorten the way. Every consecutive pair in the
chain must be walkable; neighbour lists hold the other links. A neighbour written as "N-999" is a force-jump link.

Points come from a square grid on every walkable floor of the recovered brushes plus every spawn point, item and
teleporter, so all combat areas, corridors, item spots and both ends of every teleporter are covered. Links:
  walk  - grid neighbours over a continuous floor (steps of at most 18 units, never into lava/slime)
  drop  - one way, down a ledge of up to 320 units
  jump  - force-jump link up to 112 units higher (NicJK bots force jump)
  teleport - from the teleporter trigger to its destination (one way)
At most 4096 entries (MAX_WPARRAY_SIZE): the grid spacing grows until the chain fits."""
import json, math, time
import numpy as np
from collections import deque

MAXWP = 4096
CELL = 128.0
STEP = 18.0
HEAD = 64.0


class Collision:
    def __init__(self, tris):
        self.T = np.asarray(tris, np.float64).reshape(-1, 3, 3)
        T = self.T
        n = np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0]); ln = np.linalg.norm(n, axis=1)
        self.UP = np.flatnonzero((ln > 1e-6) & (n[:, 2] > 0.7 * ln))
        self.FLAT = np.flatnonzero(np.abs(n[:, 2]) > 1e-6 * np.maximum(ln, 1e-9))
        self.BU = self._bucket(self.UP); self.BF = self._bucket(self.FLAT); self.BA = self._bucket(np.arange(len(T)))

    def _bucket(self, ids):
        T = self.T
        mn = T[ids].min(1); mx = T[ids].max(1)
        gx0 = np.floor(mn[:, 0] / CELL).astype(np.int64); gx1 = np.floor(mx[:, 0] / CELL).astype(np.int64)
        gy0 = np.floor(mn[:, 1] / CELL).astype(np.int64); gy1 = np.floor(mx[:, 1] / CELL).astype(np.int64)
        d = {}
        for k in range(len(ids)):
            for gx in range(gx0[k], gx1[k] + 1):
                for gy in range(gy0[k], gy1[k] + 1):
                    d.setdefault((gx, gy), []).append(ids[k])
        return {k: np.array(v, np.int64) for k, v in d.items()}

    def column_hits(self, P, bk):
        T = self.T
        out = [np.zeros(0)] * len(P)
        key = np.floor(P / CELL).astype(np.int64)
        order = np.lexsort((key[:, 1], key[:, 0])); ks = key[order]
        st = np.flatnonzero(np.r_[True, (ks[1:] != ks[:-1]).any(1)])
        for a, b in zip(st, np.r_[st[1:], len(ks)]):
            fi = bk.get((int(ks[a, 0]), int(ks[a, 1])))
            if fi is None:
                continue
            A = T[fi, 0]; e1 = T[fi, 1] - A; e2 = T[fi, 2] - A
            det = e1[:, 0] * e2[:, 1] - e1[:, 1] * e2[:, 0]
            pi = order[a:b]
            for s in range(0, len(pi), 128):
                q = P[pi[s:s + 128]]
                dx = q[:, None, 0] - A[None, :, 0]; dy = q[:, None, 1] - A[None, :, 1]
                with np.errstate(divide='ignore', invalid='ignore'):
                    u = (dx * e2[None, :, 1] - dy * e2[None, :, 0]) / det[None, :]
                    v = (dy * e1[None, :, 0] - dx * e1[None, :, 1]) / det[None, :]
                ins = (np.abs(det)[None, :] > 1e-9) & (u >= -1e-4) & (v >= -1e-4) & (u + v <= 1 + 1e-4)
                z = A[None, :, 2] + u * e1[None, :, 2] + v * e2[None, :, 2]
                for r, p in enumerate(pi[s:s + 128]):
                    out[p] = np.sort(z[r][ins[r]])
        return out

    def seg_hits(self, p0, p1):
        T = self.T
        lo = np.minimum(p0, p1); hi = np.maximum(p0, p1)
        ids = [self.BA[(gx, gy)] for gx in range(int(np.floor(lo[0] / CELL)), int(np.floor(hi[0] / CELL)) + 1)
               for gy in range(int(np.floor(lo[1] / CELL)), int(np.floor(hi[1] / CELL)) + 1) if (gx, gy) in self.BA]
        if not ids:
            return False
        fi = np.unique(np.concatenate(ids))
        A = T[fi, 0]; e1 = T[fi, 1] - A; e2 = T[fi, 2] - A
        d = p1 - p0
        h = np.cross(np.broadcast_to(d, e2.shape), e2); a = (e1 * h).sum(1)
        ok = np.abs(a) > 1e-9
        f = np.where(ok, 1.0 / np.where(ok, a, 1.0), 0.0)
        s = p0 - A; u = f * (s * h).sum(1)
        q = np.cross(s, e1); v = f * (q * d).sum(1); t = f * (e2 * q).sum(1)
        return bool((ok & (u >= 0) & (u <= 1) & (v >= 0) & (u + v <= 1) & (t >= 0) & (t <= 1)).any())


def in_volumes(P, vols, margin=0.0):
    """points (n,3) inside any convex volume given as (normals (k,3), dists (k,))"""
    r = np.zeros(len(P), bool)
    for N, D in vols:
        r |= ((P @ N.T) - D[None, :] <= margin).all(axis=1)
    return r


def floor_below(col, x, y, z, maxdrop=256.0):
    f = col.column_hits(np.array([[x, y]]), col.BU)[0]
    f = f[(f <= z + 4) & (f >= z - maxdrop)]
    return float(f.max()) if len(f) else None


def generate(tris, hazards, teleports, anchors, out_path, spacing=None, log=print):
    """tris: collision triangles; hazards: [(N, D)] lava/slime/hurt volumes; teleports: [(src xyz, dst xyz)];
    anchors: [xyz] spawn points and items that must get a waypoint"""
    t0 = time.time()
    col = Collision(tris)
    lo = col.T.reshape(-1, 3).min(0); hi = col.T.reshape(-1, 3).max(0)
    area = (hi[0] - lo[0]) * (hi[1] - lo[1])
    S = spacing or max(64.0, round(math.sqrt(area / 2500.0) / 16) * 16)
    for attempt in range(8):
        rep = _build(col, lo, hi, S, hazards, teleports, anchors, out_path, log, t0)
        if rep is not None:
            return rep
        S *= 1.2
        log('too many entries, spacing %.0f' % S)
    raise RuntimeError('bot routes do not fit in %d entries' % MAXWP)


def _build(col, lo, hi, S, hazards, teleports, anchors, out_path, log, t0):
    xs = np.arange(lo[0] + S / 2, hi[0], S); ys = np.arange(lo[1] + S / 2, hi[1], S)
    GX, GY = np.meshgrid(xs, ys); G = np.stack([GX.ravel(), GY.ravel()], 1)
    fl = col.column_hits(G, col.BU); ce = col.column_hits(G, col.BF)
    nodes = []
    for k in range(len(G)):
        for z in fl[k]:
            above = ce[k][ce[k] > z + 4]
            if len(above) and above[0] < z + HEAD:
                continue
            nodes.append((k % len(xs), k // len(xs), G[k, 0], G[k, 1], z, 0))
    # anchors (spawns, items, teleporter ends) on the floor under them
    for a in anchors:
        z = floor_below(col, a[0], a[1], a[2] + 8)
        if z is None:
            continue
        gi = int(round((a[0] - xs[0]) / S)); gj = int(round((a[1] - ys[0]) / S))
        nodes.append((gi, gj, a[0], a[1], z, 1))
    nodes = np.array(nodes, np.float64)
    # nodes outside the map: Quake's outer void is solid, so a floor point with solid all around is no floor;
    # keep points whose body is not inside a hazard volume
    body = nodes[:, 2:5] + [0, 0, 24]
    haz = in_volumes(body, hazards, 8.0) if hazards else np.zeros(len(nodes), bool)
    nodes = nodes[~haz]
    log('bot routes: spacing %.0f, candidate points %d (%d in hazards)  %.0fs' % (S, len(nodes), int(haz.sum()), time.time() - t0))

    idx_of = {}
    for i, n in enumerate(nodes):
        idx_of.setdefault((int(n[0]), int(n[1])), []).append(i)
    pairs = set()
    for i, n in enumerate(nodes):
        gi, gj = int(n[0]), int(n[1])
        for dgi in (-1, 0, 1):
            for dgj in (-1, 0, 1):
                for j in idx_of.get((gi + dgi, gj + dgj), []):
                    if j != i and abs(nodes[j, 4] - n[4]) < 330 and np.hypot(*(nodes[j, 2:4] - n[2:4])) < S * 1.6:
                        pairs.add((min(i, j), max(i, j)))
    pairs = sorted(pairs)
    edges = {}          # (i, j) -> kind ('w' both ways, 'd' drop i->j, 'j' jump i->j)
    for i, j in pairs:
        a = nodes[i, 2:5]; b = nodes[j, 2:5]
        L = np.hypot(*(b[:2] - a[:2]))
        m = max(2, int(np.ceil(L / 16.0)) + 1)
        t = np.linspace(0, 1, m)
        P = a[:2] + (b[:2] - a[:2]) * t[:, None]
        F = col.column_hits(P, col.BU)
        prev = a[2]; ok = True; zs = []
        for k in range(m):
            f = F[k]
            f = f[f <= prev + STEP + 0.5]
            if not len(f):
                ok = False; break
            c = f.max()
            if prev - c > STEP:
                ok = False; break
            prev = c; zs.append(c)
        walk = ok and abs(prev - b[2]) <= 1.0
        if walk:
            P3 = np.c_[P, np.array(zs) + 24]
            if hazards and in_volumes(P3, hazards, 8.0).any():
                continue
            if any(col.seg_hits(a + [0, 0, h], b + [0, 0, h]) for h in (30.0, 56.0)):
                continue
            edges[(i, j)] = 'w'
            continue
        # drop or jump between different heights: straight body line at the upper height must be clear
        hi_i, lo_i = (i, j) if a[2] > b[2] else (j, i)
        H = nodes[hi_i, 2:5]; Lw = nodes[lo_i, 2:5]
        dz = H[2] - Lw[2]
        if dz < STEP or L > S * 1.6:
            continue
        top = np.array([Lw[0], Lw[1], H[2]])
        if any(col.seg_hits(H + [0, 0, h], top + [0, 0, h]) for h in (30.0, 56.0)):
            continue
        if col.seg_hits(top + [0, 0, 30], Lw + [0, 0, 30]):
            continue
        if dz <= 320:
            edges[(hi_i, lo_i)] = 'd'
        if dz <= 112:
            edges[(lo_i, hi_i)] = 'j'
    # teleporters
    tele = 0
    for src, dst in teleports:
        zs = floor_below(col, src[0], src[1], src[2] + 8); zd = floor_below(col, dst[0], dst[1], dst[2] + 8)
        if zs is None or zd is None:
            continue
        a = np.argmin(np.linalg.norm(nodes[:, 2:5] - [src[0], src[1], zs], axis=1))
        b = np.argmin(np.linalg.norm(nodes[:, 2:5] - [dst[0], dst[1], zd], axis=1))
        if a != b:
            edges[(int(a), int(b))] = 't'; tele += 1
    out_adj = [dict() for _ in range(len(nodes))]
    for (i, j), kind in edges.items():
        if kind == 'w':
            out_adj[i][j] = 'w'; out_adj[j][i] = 'w'
        else:
            out_adj[i][j] = kind
    und = [set() for _ in range(len(nodes))]
    for i in range(len(nodes)):
        for j in out_adj[i]:
            und[i].add(j); und[j].add(i)
    # keep the biggest strongly reachable part: points reachable from and to the biggest walk group
    comp = -np.ones(len(nodes), np.int64); nc = 0
    for s in range(len(nodes)):
        if comp[s] >= 0:
            continue
        dq = deque([s]); comp[s] = nc
        while dq:
            u = dq.popleft()
            for w in und[u]:
                if comp[w] < 0:
                    comp[w] = nc; dq.append(w)
        nc += 1
    sizes = np.bincount(comp, minlength=nc)
    keep = sizes[comp] >= 6
    log('links: %d walk, %d drop, %d jump, %d teleport; groups %d, kept %d points  %.0fs' % (
        sum(1 for k in edges.values() if k == 'w'), sum(1 for k in edges.values() if k == 'd'),
        sum(1 for k in edges.values() if k == 'j'), tele, nc, int(keep.sum()), time.time() - t0))

    # chain over walk links (both ways) so consecutive entries are always walkable
    walk_adj = [[j for j, k in out_adj[i].items() if k == 'w' and out_adj[j].get(i) == 'w'] for i in range(len(nodes))]
    visited = np.zeros(len(nodes), bool); chain = []

    def path_between(a, b):
        prev = {a: -1}; dq = deque([a])
        while dq:
            u = dq.popleft()
            if u == b:
                break
            for w in walk_adj[u]:
                if w not in prev:
                    prev[w] = u; dq.append(w)
        if b not in prev:
            return None
        p = []; u = b
        while u != a:
            p.append(u); u = prev[u]
        return p[::-1]

    order = np.argsort(-sizes[comp] * 1e6 + np.arange(len(nodes)))
    for s in order:
        if not keep[s] or visited[s]:
            continue
        stack = [s]; last = None
        while stack:
            u = stack.pop()
            if visited[u]:
                continue
            if last is not None and u not in walk_adj[last]:
                p = path_between(last, u)
                if p is None:
                    chain.append(-1); chain.append(u)
                else:
                    chain.extend(p)
            else:
                chain.append(u)
            visited[u] = True; last = u
            nb = [w for w in walk_adj[u] if not visited[w] and keep[w]]
            nb.sort(key=lambda w: -sum(1 for x in walk_adj[w] if not visited[x]))
            stack.extend(nb)
        chain.append(-1)
    ent = []; brk = set()
    for c in chain:
        if c < 0:
            if ent:
                brk.add(len(ent) - 1)
            continue
        ent.append(c)
    if len(ent) > MAXWP:
        return None
    first_idx = {}
    for k, c in enumerate(ent):
        first_idx.setdefault(c, k)
    lines = []
    for k, c in enumerate(ent):
        x, y, z = nodes[c, 2], nodes[c, 3], nodes[c, 4] + 24.0
        nb = []
        for w, kind in sorted(out_adj[c].items()):
            if w in first_idx and first_idx[w] != k:
                nb.append('%d-999 ' % first_idx[w] if kind == 'j' else '%d ' % first_idx[w])
        nb = nb[:32]
        dn = float(np.linalg.norm(nodes[ent[k + 1], 2:5] - nodes[c, 2:5])) if (k + 1 < len(ent) and k not in brk) else 0.0
        lines.append('%d 0 0.000000 (%.1f %.1f %.1f) { %s} %.1f\n' % (k, x, y, z, ''.join(nb), dn))
    data = ''.join(lines).encode('ascii')
    if len(data) >= 524288:
        return None
    open(out_path, 'wb').write(data)
    covered = int(sum(1 for c in set(ent) if nodes[c, 5] == 1))
    rep = {'spacing': S, 'candidate_points': len(nodes), 'entries': len(ent), 'points': len(set(ent)),
           'walk_links': sum(1 for k in edges.values() if k == 'w'), 'drop_links': sum(1 for k in edges.values() if k == 'd'),
           'jump_links': sum(1 for k in edges.values() if k == 'j'), 'teleport_links': tele,
           'anchors': len(anchors), 'anchors_on_route': covered, 'bytes': len(data), 'seconds': round(time.time() - t0, 1)}
    json.dump(rep, open(out_path + '.json', 'w'), indent=1)
    return rep
