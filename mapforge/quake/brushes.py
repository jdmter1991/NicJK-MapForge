"""Brush recovery from a compiled Quake 1 BSP.

The hull-0 node tree splits space into convex leafs; every leaf with solid, sky or liquid contents is a convex
volume, so it is a brush. Walking the tree and splitting a bounding box by each node plane gives every leaf's
volume exactly (its faces come out already pruned). Each brush side keeps the BSP plane it lies on, so the
face that was drawn there (same plane, facing out of the volume) gives the side its texture and texture axes."""
import numpy as np

EPS = 0.01


def _clip(poly, n, d, keep_back=True):
    """part of a convex polygon (k,3) on the back side (n·x <= d) or front side"""
    dist = poly @ n - d
    if not keep_back:
        dist = -dist
    if (dist <= EPS).all():
        return poly
    if (dist >= -EPS).all():
        return None
    out = []
    k = len(poly)
    for i in range(k):
        p, q = poly[i], poly[(i + 1) % k]
        dp, dq = dist[i], dist[(i + 1) % k]
        if dp <= EPS:
            out.append(p)
        if (dp < -EPS and dq > EPS) or (dp > EPS and dq < -EPS):
            t = dp / (dp - dq)
            out.append(p + t * (q - p))
    if len(out) < 3:
        return None
    return np.array(out)


def base_winding(n, d, size):
    """large square on the plane n·x = d"""
    ax = int(np.argmax(np.abs(n)))
    up = np.array([0.0, 0.0, 1.0]) if ax != 2 else np.array([1.0, 0.0, 0.0])
    up = up - n * (up @ n); up /= np.linalg.norm(up)
    rt = np.cross(up, n)
    org = n * d
    up *= size; rt *= size
    return np.array([org - rt + up, org + rt + up, org + rt - up, org - rt - up])


class Polytope:
    """convex volume: list of faces (key, normal, dist, winding); outward normals, volume on the back side"""
    __slots__ = ('faces',)

    def __init__(self, faces):
        self.faces = faces

    @staticmethod
    def box(mins, maxs):
        f = []
        for ax in range(3):
            for s in (1.0, -1.0):
                n = np.zeros(3); n[ax] = s
                d = maxs[ax] if s > 0 else -mins[ax]
                w = base_winding(n, d, 1e5)
                for a2 in range(3):
                    if a2 == ax: continue
                    for s2 in (1.0, -1.0):
                        n2 = np.zeros(3); n2[a2] = s2
                        w = _clip(w, n2, maxs[a2] if s2 > 0 else -mins[a2])
                f.append((None, n, d, w))
        return Polytope(f)

    def split(self, key, n, d):
        """(back part with outward face key/n/d, front part with outward face key'/-n/-d); either may be None"""
        back, front = [], []
        for f in self.faces:
            # a face lying on the splitting plane is replaced by the new cap (no duplicate coplanar sides)
            dd = f[3] @ n - d
            if (np.abs(dd) <= EPS).all() and abs(abs(f[1] @ n) - 1.0) < 1e-6:
                continue
            b = _clip(f[3], n, d, True)
            if b is not None:
                back.append((f[0], f[1], f[2], b))
            fr = _clip(f[3], n, d, False)
            if fr is not None:
                front.append((f[0], f[1], f[2], fr))
        cap = base_winding(n, d, 1e5)
        for f in self.faces:
            if abs(abs(f[1] @ n) - 1.0) < 1e-6 and abs(f[2] - (d if f[1] @ n > 0 else -d)) < EPS:
                continue
            cap = _clip(cap, f[1], f[2], True)
            if cap is None:
                break
        if cap is not None and _area(cap) > 0.01:
            back.append((key + (0,), n, d, cap))
            front.append((key + (1,), -n, -d, cap[::-1].copy()))
        return (Polytope(back) if len(back) >= 4 else None, Polytope(front) if len(front) >= 4 else None)


def _area(w):
    c = np.zeros(3)
    for i in range(1, len(w) - 1):
        c += np.cross(w[i] - w[0], w[i + 1] - w[0])
    return 0.5 * np.linalg.norm(c)


def model_volumes(bsp, mi, pad=64.0):
    """[(contents, Polytope)] for every non-empty leaf of brush model mi"""
    m = bsp.models[mi]
    mins = m['mins'] - pad; maxs = m['maxs'] + pad
    out = []
    stack = [(m['headnode'], Polytope.box(mins, maxs))]
    while stack:
        node, poly = stack.pop()
        if node < 0:
            leaf = -1 - node
            c = int(bsp.leaf_contents[leaf]) if leaf < len(bsp.leaf_contents) else -1
            if c != -1:
                out.append((c, poly))
            continue
        p = int(bsp.node_plane[node])
        n = bsp.plane_n[p]; d = bsp.plane_d[p]
        # children[0] is the front (n·x >= d), children[1] the back
        back, front = poly.split((p,), n, d)
        ch = bsp.node_children[node]
        if front is not None:
            stack.append((int(ch[0]), front))
        if back is not None:
            stack.append((int(ch[1]), back))
    return out


def poly_overlap_area(a, b, n):
    """area of the intersection of two convex coplanar polygons (b clipped by a's edges)"""
    k = len(a)
    c = b
    for i in range(k):
        e = a[(i + 1) % k] - a[i]
        en = np.cross(e, n)          # outward edge normal for a counter-clockwise polygon seen along n
        ln = np.linalg.norm(en)
        if ln < 1e-9:
            continue
        en /= ln
        c = _clip(c, en, en @ a[i], True)
        if c is None:
            return 0.0
    return _area(c)


def orient_ccw(w, n):
    """winding made counter-clockwise around n"""
    c = np.zeros(3)
    for i in range(1, len(w) - 1):
        c += np.cross(w[i] - w[0], w[i + 1] - w[0])
    return w if c @ n >= 0 else w[::-1].copy()
