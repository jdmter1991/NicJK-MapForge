"""The one place where SWTOR space becomes Jedi Academy space. What has passed through here is never converted again.

SWTOR: x, y up, z. JA: x, y, z up. A point: JA = 310 * (x, -z, y) of the point minus the map's centre. The axes are turned,
not mirrored (determinant +1). The exporter converts the same way; the worker asks it for the centre with every conversion and
stops when its numbers are not the ones here (centre_of)."""
import math

import numpy as np

UNITS = 310.0
I3 = np.eye(3)
# as a matrix: the unit vectors of SWTOR's x, z and y, that of z turned round
C = np.stack([I3[0], 0.0 - I3[2], I3[1]])
# CROSS[k] @ v is the cross product of axis k and v
CROSS = [np.cross(I3[k], I3).T for k in range(3)]


def turn(axis, degrees):
    """The right-handed rotation about axis 0, 1 or 2 (x, y, z), by Rodrigues' formula."""
    a = math.radians(degrees)
    return I3 + math.sin(a) * CROSS[axis] + (1.0 - math.cos(a)) * (CROSS[axis] @ CROSS[axis])


def rotation(deg):
    """A record's rotation: its three angles are turns about the fixed axes, first z, then x, then y."""
    out = I3
    for axis in (2, 0, 1):
        out = turn(axis, float(deg[axis])) @ out
    return out


def matrix(record):
    """The 4x4 (for column vectors) that puts a record into the space of its parent: scaled, then turned, then moved."""
    linear = rotation(record.get("rot") or (0, 0, 0)) @ np.diag(np.array(record.get("scale") or (1, 1, 1), np.float64))
    return np.vstack([np.column_stack([linear, record.get("pos") or (0, 0, 0)]), (0, 0, 0, 1)])


def worlds(records):
    """{id: 4x4} of a room's records. What hangs on a parent moves, turns and scales with it; a ring of parents is cut open."""
    rows = {r["id"]: r for r in records}
    out = {}
    for rid in rows:
        chain = []
        while rid in rows and rid not in out and rid not in chain:
            chain.append(rid)
            rid = rows[rid].get("parent")
        w = np.eye(4) if rid in chain else out.get(rid, np.eye(4))
        for rid in reversed(chain):
            w = out[rid] = w @ matrix(rows[rid])
    return out


def point(p, centre):
    return ((np.asarray(p, np.float64) - np.asarray(centre, np.float64)) @ C.T) * UNITS


def back(p, centre):
    return (np.asarray(p, np.float64) / UNITS) @ C + np.asarray(centre, np.float64)


def centre_of(to_ja):
    """The SWTOR point that becomes 0 0 0, out of the exporter's own conversion of a point. ValueError when that conversion has
    other axes or another scale than this module: effects, routes and checks would not stand where its geometry stands."""
    centre = -back(to_ja(np.zeros(3)), np.zeros(3))
    for p in (centre, *(centre + 100.0 * I3)):
        if np.abs(np.asarray(to_ja(p), np.float64) - point(p, centre)).max() > 0.01:
            raise ValueError("the Studio converts coordinates in another way than this version of MapForge")
    return centre


def placement(w, centre):
    """A 4x4 of SWTOR -> (origin, 3x3) that places a model whose own vertices were turned with C."""
    w = np.asarray(w, np.float64)
    return point(w[:3, 3], centre), C @ w[:3, :3] @ C.T


def axes_and_scale(w):
    """-> (axes, scale, bent). axes: where the source's own x, y and z point in JA, three unit rows that always are a rotation.
    scale: the size along each; a mirrored placement has a negative z. bent: by how many degrees one of the source's axes stands
    off the one given here. It is 0 unless something turned hangs below something scaled unevenly: that is no rotation with a
    scale any more, and the nearest one stands for it."""
    m = C @ np.asarray(w, np.float64)[:3, :3]
    flip = np.diag([1.0, 1.0, -1.0 if np.linalg.det(m) < 0 else 1.0])
    u, _, v = np.linalg.svd(m @ flip)
    if np.linalg.det(u @ v) < 0:                    # (something without a thickness: both of its sides fit, one is a rotation)
        u[:, 2] = -u[:, 2]
    r = u @ v
    scale = (r * m).sum(0)
    rest = np.linalg.norm(m - r * scale, axis=0)
    return r.T, scale, math.degrees(max(math.atan2(a, abs(s)) if a > 1e-9 else 0.0 for a, s in zip(rest, scale)))


def inside(p, box):
    """box: None, [x0, z0, x1, z1] or [x0, z0, x1, z1, y0, y1] in SWTOR units (1 unit = 310 JA units). Its far sides are outside."""
    if not box:
        return True
    ranges = [(p[0], box[0], box[2]), (p[2], box[1], box[3])] + ([(p[1], box[4], box[5])] if len(box) == 6 else [])
    return all(low <= v < high for v, low, high in ranges)
