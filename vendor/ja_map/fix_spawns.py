"""Player starts for a WoW map made by wow.export, recomputed from its .tworld and written into its built .bsp.

The starts go on the floor a player can walk to from the playable middle of the map:
  - a top-down height map of every opaque surface (the highest surface over each cell),
  - cells joined to their neighbours where both are walkable (upward, under open sky, not under water)
    and the step between them is small enough to walk,
  - the walkable area that covers the most of the middle of the map is the playable one
    (mountain tops, roofs and scenery that cannot be walked to from it are left out),
  - starts on its flat cells away from its edges, nearest the middle first, spread out.

    python fix_spawns.py <map.tworld> <map.bsp> [--count 32] [--debug out.png] [--dry]
"""
import argparse, math, os, re, struct, sys, warnings
warnings.filterwarnings("ignore", category=RuntimeWarning)
from collections import deque
import numpy as np

CELL = 64.0          # height map cell (game units)
LIMIT = 65000.0      # the collision reaches this far from the origin
STEP = 64.0          # most a walk may climb between neighbouring cells (45 degrees, as UP)
FLAT = 20.0          # a start's neighbours are within this height
UP = 0.7             # walkable: the surface normal's z at least this
MIDDLE = 8000.0      # the playable area is the one covering the most cells within this of the middle
SPACING = 256.0
TWMAT_BLEND, TWMAT_WATER = 1, 2


def read_tworld(path):
    b = open(path, 'rb').read()
    if b[:4] != b'TWLD':
        sys.exit('not a tworld file: ' + path)
    nm, nmesh, nsub, ni, nv, nidx = struct.unpack_from('<6I', b, 8)
    o = 112
    mats = []
    for _ in range(nm):
        name = b[o:o + 64].split(b'\0')[0].decode('latin1')
        flags = struct.unpack_from('<I', b, o + 76)[0]
        mats.append((name, flags))
        o += 80
    meshes = np.frombuffer(b, '<u4', nmesh * 15, o).reshape(nmesh, 15)
    o += 60 * nmesh
    subs = np.frombuffer(b, '<u4', nsub * 4, o).reshape(nsub, 4)
    o += 16 * nsub
    inst = np.frombuffer(b, '<u4', ni * 17, o).reshape(ni, 17)
    inst_mesh = inst[:, 0].copy()
    inst_m = inst[:, 1:13].view('<f4').reshape(ni, 3, 4)
    o += 68 * ni
    verts = np.frombuffer(b, '<f4', nv * 8, o).reshape(nv, 8)[:, :3]
    o += 32 * nv
    idx = np.frombuffer(b, '<u4', nidx, o)
    return mats, meshes, subs, inst_mesh, inst_m, verts, idx


class HeightMap:
    def __init__(self, lo, hi):
        self.lo = np.array(lo, float)
        self.n = np.ceil((np.array(hi, float) - self.lo) / CELL).astype(int) + 1
        self.top = np.full(self.n[0] * self.n[1], -np.inf, np.float32)
        self.up = np.zeros(self.n[0] * self.n[1], np.float32)
        self.water = np.full(self.n[0] * self.n[1], -np.inf, np.float32)

    def add(self, tri, water=False):
        """tri: (n, 3, 3) world triangles: the highest one over each cell centre."""
        if len(tri) == 0:
            return
        a, b, c = tri[:, 0], tri[:, 1], tri[:, 2]
        nrm = np.cross(b - a, c - a)
        ln = np.linalg.norm(nrm, axis=1)
        ok = ln > 1e-6
        a, b, c, nrm, ln = a[ok], b[ok], c[ok], nrm[ok], ln[ok]
        upz = np.abs(nrm[:, 2]) / ln
        d = (b[:, 1] - c[:, 1]) * (a[:, 0] - c[:, 0]) + (c[:, 0] - b[:, 0]) * (a[:, 1] - c[:, 1])
        ok = np.abs(d) > 1e-6
        a, b, c, upz, d = a[ok], b[ok], c[ok], upz[ok], d[ok]
        x0 = np.minimum(np.minimum(a[:, 0], b[:, 0]), c[:, 0]); x1 = np.maximum(np.maximum(a[:, 0], b[:, 0]), c[:, 0])
        y0 = np.minimum(np.minimum(a[:, 1], b[:, 1]), c[:, 1]); y1 = np.maximum(np.maximum(a[:, 1], b[:, 1]), c[:, 1])
        i0 = np.ceil((x0 - self.lo[0]) / CELL - 0.5).astype(int); i1 = np.floor((x1 - self.lo[0]) / CELL - 0.5).astype(int)
        j0 = np.ceil((y0 - self.lo[1]) / CELL - 0.5).astype(int); j1 = np.floor((y1 - self.lo[1]) / CELL - 0.5).astype(int)
        i0 = np.maximum(i0, 0); j0 = np.maximum(j0, 0)
        i1 = np.minimum(i1, self.n[0] - 1); j1 = np.minimum(j1, self.n[1] - 1)
        w = i1 - i0 + 1; h = j1 - j0 + 1
        has = (w > 0) & (h > 0)
        sel = np.nonzero(has)[0]
        if len(sel) == 0:
            return
        # every cell centre in each triangle's box (in batches so the arrays stay small)
        cnt = (w[sel] * h[sel])
        order = np.argsort(cnt)
        sel, cnt = sel[order], cnt[order]
        start = 0
        while start < len(sel):
            tot = np.cumsum(cnt[start:])
            end = start + max(1, int(np.searchsorted(tot, 4_000_000)))
            s = sel[start:end]; k = cnt[start:end]
            t = np.repeat(s, k)
            off = np.arange(len(t)) - np.repeat(np.cumsum(k) - k, k)
            ii = i0[t] + off % w[t]; jj = j0[t] + off // w[t]
            px = self.lo[0] + (ii + 0.5) * CELL; py = self.lo[1] + (jj + 0.5) * CELL
            A, B, C, D = a[t], b[t], c[t], d[t]
            l1 = ((B[:, 1] - C[:, 1]) * (px - C[:, 0]) + (C[:, 0] - B[:, 0]) * (py - C[:, 1])) / D
            l2 = ((C[:, 1] - A[:, 1]) * (px - C[:, 0]) + (A[:, 0] - C[:, 0]) * (py - C[:, 1])) / D
            l3 = 1 - l1 - l2
            inside = (l1 >= -1e-4) & (l2 >= -1e-4) & (l3 >= -1e-4)
            z = (l1 * A[:, 2] + l2 * B[:, 2] + l3 * C[:, 2])[inside]
            cell = (ii * self.n[1] + jj)[inside]
            u = upz[t][inside]
            if water:
                np.maximum.at(self.water, cell, z.astype(np.float32))
            else:
                o = np.lexsort((z, cell))
                cell, z, u = cell[o], z[o], u[o]
                last = np.r_[cell[1:] != cell[:-1], True]
                cell, z, u = cell[last], z[last], u[last]
                better = z > self.top[cell]
                self.top[cell[better]] = z[better]
                self.up[cell[better]] = u[better]
            start = end


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('tworld'); ap.add_argument('bsp')
    ap.add_argument('--count', type=int, default=32)
    ap.add_argument('--debug'); ap.add_argument('--dry', action='store_true')
    ap.add_argument('--box', type=float, nargs=4, metavar=('X0', 'Y0', 'X1', 'Y1'),
                    help='the playable area (game units): the starts go in it, nearest its middle')
    args = ap.parse_args()

    mats, meshes, subs, inst_mesh, inst_m, verts, idx = read_tworld(args.tworld)
    mat_skip = np.array([bool(f & TWMAT_BLEND) and not (f & TWMAT_WATER) for _, f in mats])
    mat_water = np.array([bool(f & TWMAT_WATER) for _, f in mats])
    # per mesh: its solid and its water triangles (vertex indexes into verts)
    solid_of, water_of = {}, {}
    for mi in np.unique(inst_mesh):
        fv, nvm, fi, ni_, _, fs, _, _, ns = meshes[mi][:9]
        sol, wat = [], []
        for s in subs[fs:fs + ns]:
            mat, first, count = int(s[0]), int(s[1]), int(s[2])
            tri = idx[fi + first: fi + first + count].astype(np.int64) + fv
            if mat_water[mat]:
                wat.append(tri)
            elif not mat_skip[mat]:
                sol.append(tri)
        solid_of[mi] = np.concatenate(sol).reshape(-1, 3) if sol else None
        water_of[mi] = np.concatenate(wat).reshape(-1, 3) if wat else None

    # the area: where the placements are, within the collision limit
    hm = HeightMap((-LIMIT, -LIMIT), (LIMIT, LIMIT))
    batch_s, batch_w, nb = [], [], 0
    def flush():
        nonlocal batch_s, batch_w, nb
        if batch_s:
            hm.add(np.concatenate(batch_s))
        if batch_w:
            hm.add(np.concatenate(batch_w), water=True)
        batch_s, batch_w, nb = [], [], 0
    for k in range(len(inst_mesh)):
        mi = int(inst_mesh[k]); M = inst_m[k].astype(np.float64)
        for src, out in ((solid_of[mi], batch_s), (water_of[mi], batch_w)):
            if src is None:
                continue
            p = verts[src].astype(np.float64)            # (n, 3, 3)
            w = p @ M[:, :3].T + M[:, 3]
            keep = np.all(np.abs(w) < LIMIT, axis=(1, 2))
            out.append(w[keep]); nb += int(keep.sum())
        if nb > 2_000_000:
            flush()
    flush()

    nx, ny = hm.n
    top = hm.top.reshape(nx, ny); up = hm.up.reshape(nx, ny); water = hm.water.reshape(nx, ny)
    covered = np.isfinite(top)
    wet = np.isfinite(water) & (water > top + 16)
    walk = covered & (up >= UP) & ~wet

    # walkable areas: neighbours joined where the step is small
    label = np.full((nx, ny), -1, np.int32)
    sizes, mids = [], []
    cx, cy = (np.arange(nx) + 0.5) * CELL - LIMIT, (np.arange(ny) + 0.5) * CELL - LIMIT
    if args.box:
        x0, y0, x1, y1 = args.box
        mx, my = (x0 + x1) / 2, (y0 + y1) / 2
        in_box = (cx[:, None] >= min(x0, x1)) & (cx[:, None] <= max(x0, x1)) & (cy[None, :] >= min(y0, y1)) & (cy[None, :] <= max(y0, y1))
        mid_mask = in_box & (((cx[:, None] - mx) ** 2 + (cy[None, :] - my) ** 2) < (MIDDLE * 2) ** 2)
    else:
        mx = my = 0.0
        in_box = np.ones((nx, ny), bool)
        mid_mask = (cx[:, None] ** 2 + cy[None, :] ** 2) < MIDDLE ** 2
    ok_e = walk[:-1, :] & walk[1:, :] & (np.abs(top[:-1, :] - top[1:, :]) <= STEP)   # (i,j)-(i+1,j)
    ok_n = walk[:, :-1] & walk[:, 1:] & (np.abs(top[:, :-1] - top[:, 1:]) <= STEP)   # (i,j)-(i,j+1)
    for si, sj in zip(*np.nonzero(walk)):
        if label[si, sj] >= 0:
            continue
        L = len(sizes); label[si, sj] = L
        q = deque([(si, sj)]); n = 0; m = 0
        while q:
            i, j = q.popleft(); n += 1; m += mid_mask[i, j]
            if i + 1 < nx and ok_e[i, j] and label[i + 1, j] < 0: label[i + 1, j] = L; q.append((i + 1, j))
            if i > 0 and ok_e[i - 1, j] and label[i - 1, j] < 0: label[i - 1, j] = L; q.append((i - 1, j))
            if j + 1 < ny and ok_n[i, j] and label[i, j + 1] < 0: label[i, j + 1] = L; q.append((i, j + 1))
            if j > 0 and ok_n[i, j - 1] and label[i, j - 1] < 0: label[i, j - 1] = L; q.append((i, j - 1))
        sizes.append(n); mids.append(m)
    if not sizes:
        sys.exit('no walkable floor')
    best = max(range(len(sizes)), key=lambda L: (mids[L], sizes[L]))
    area = label == best
    print(f'walkable areas {len(sizes)}; the playable one: {sizes[best]} cells ({sizes[best] * CELL * CELL / 39370 / 39370:.3f} square km), {mids[best]} in the middle')

    # starts: cells of that area whose neighbours (two cells out) are all in it at about the same height
    good = area & in_box
    for di, dj in ((2, 0), (-2, 0), (0, 2), (0, -2), (1, 1), (-1, -1), (1, -1), (-1, 1)):
        sh_a = np.zeros_like(area); sh_t = np.full_like(top, np.nan)
        si = slice(max(di, 0), nx + min(di, 0)); ti = slice(max(-di, 0), nx + min(-di, 0))
        sj = slice(max(dj, 0), ny + min(dj, 0)); tj = slice(max(-dj, 0), ny + min(-dj, 0))
        sh_a[ti, tj] = area[si, sj]; sh_t[ti, tj] = top[si, sj]
        good &= sh_a & (np.abs(sh_t - top) <= FLAT)
    gi, gj = np.nonzero(good)
    px, py, pz = cx[gi], cy[gj], top[gi, gj]
    order = np.argsort((px - mx) ** 2 + (py - my) ** 2)
    spawns = []
    for k in order:
        if len(spawns) >= args.count:
            break
        if all((px[k] - s[0]) ** 2 + (py[k] - s[1]) ** 2 >= SPACING ** 2 for s in spawns):
            spawns.append((float(px[k]), float(py[k]), float(pz[k])))
    if not spawns:
        sys.exit('no start found')
    far = max(math.hypot(s[0] - mx, s[1] - my) for s in spawns)
    print(f'{len(spawns)} starts, first at {tuple(round(v) for v in spawns[0])}, furthest {round(far)} from the middle')

    if args.debug:
        from PIL import Image
        img = np.zeros((nx, ny, 3), np.uint8)
        zz = np.where(covered, top, np.nan)
        lo_z, hi_z = np.nanpercentile(zz, 1), np.nanpercentile(zz, 99)
        g = np.clip((np.nan_to_num(zz, nan=lo_z) - lo_z) / max(1, hi_z - lo_z), 0, 1)
        img[..., 0] = img[..., 1] = img[..., 2] = (40 + g * 180).astype(np.uint8) * covered
        img[walk & ~area] = (img[walk & ~area] * [0.6, 0.6, 1.0]).astype(np.uint8)
        img[area] = (img[area] * [0.5, 1.0, 0.5]).astype(np.uint8)
        img[wet] = [30, 60, 160]
        for s in spawns:
            i = int((s[0] + LIMIT) / CELL); j = int((s[1] + LIMIT) / CELL)
            img[max(0, i - 6):i + 7, max(0, j - 6):j + 7] = [255, 40, 40]
        rows, cols = np.nonzero(covered)
        im = img[rows.min():rows.max() + 1, cols.min():cols.max() + 1]
        im = np.flipud(np.transpose(im, (1, 0, 2)))   # x to the right, y up
        Image.fromarray(np.ascontiguousarray(im)).save(args.debug)

    if args.dry:
        return
    # the BSP's entity lump: the starts replaced, the rest kept
    b = bytearray(open(args.bsp, 'rb').read())
    ofs, ln = struct.unpack_from('<ii', b, 8)
    ents = b[ofs:ofs + ln].rstrip(b'\0').decode('latin1')
    if not os.path.exists(args.bsp + '.ents.bak'):
        open(args.bsp + '.ents.bak', 'w', encoding='latin1').write(ents)   # the entities as built, kept once
    blocks = re.findall(r'\{[^{}]*\}', ents)
    kept = [e for e in blocks if not re.search(r'"classname"\s+"info_player_(start|deathmatch)"', e)]
    new = []
    for i, (x, y, z) in enumerate(spawns):
        yaw = round(math.degrees(math.atan2(my - y, mx - x)))
        cls = 'info_player_start' if i == 0 else 'info_player_deathmatch'
        new.append('{\n"classname" "%s"\n"origin" "%d %d %d"\n"angle" "%d"\n}' % (cls, round(x), round(y), round(z + 25), yaw))
    text = ('\n'.join(kept[:1] + new + kept[1:]) + '\n').encode('latin1') + b'\0'
    if len(text) <= ln:
        b[ofs:ofs + ln] = text + b'\0' * (ln - len(text))
    else:
        while len(b) % 4:
            b.append(0)
        new_ofs = len(b)
        b += text
        struct.pack_into('<ii', b, 8, new_ofs, len(text))
    open(args.bsp, 'wb').write(bytes(b))
    print('written', args.bsp)


if __name__ == '__main__':
    main()
