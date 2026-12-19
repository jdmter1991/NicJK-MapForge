"""Quake's own lighting in the converted map.

The map compiler lights the converted map with the Quake light entities, which is close to Quake but not the
same picture. For an exact match this step replaces the compiled lightmaps with the light Quake itself baked:
every JA lightmap luxel is mapped back to its world point, the Quake face under that point is found, and that
face's lightmap (and coloured .lit data, when the map has it) is sampled there, bilinearly, as Quake does.

  python -m mapforge.quake.lightimport <inventory id> --profile classic|nquake [--scale F]

Runs after the compile step: exports the lightmaps (q3map2 -export), fills them, imports them (-import)."""
import argparse, glob, json, math, os, struct, subprocess
import numpy as np
from PIL import Image

from . import inventory as inv
from .build import Build, load_cfg, rp, log
from .pak import GameFS


def read_surfaces(path):
    d = open(path, 'rb').read()
    lumps = [struct.unpack_from('<ii', d, 8 + 8 * i) for i in range(18)]
    o, n = lumps[10]
    vt = np.frombuffer(d[o:o + n], dtype=np.dtype([('xyz', '<f4', 3), ('st', '<f4', 2), ('lm', '<f4', (4, 2)), ('n', '<f4', 3), ('c', 'u1', 16)]))
    o, n = lumps[11]
    idx = np.frombuffer(d[o:o + n], '<i4')
    o, n = lumps[13]
    sd = np.dtype([('shader', '<i4'), ('fog', '<i4'), ('type', '<i4'), ('fv', '<i4'), ('nv', '<i4'), ('fi', '<i4'), ('ni', '<i4'),
                   ('lstyles', 'u1', 4), ('vstyles', 'u1', 4), ('lmnum', '<i4', 4), ('lmx', '<i4', 4), ('lmy', '<i4', 4),
                   ('lmw', '<i4'), ('lmh', '<i4'), ('lmorg', '<f4', 3), ('lmvecs', '<f4', (3, 3)), ('pw', '<i4'), ('ph', '<i4')])
    su = np.frombuffer(d[o:o + n], dtype=sd)
    return vt, idx, su


class QuakeLight:
    """samples Quake's baked light at world points on a face"""

    def __init__(self, bsp, lit=None, scale=1.0):
        self.b = bsp
        o, n = bsp.lumps[8]
        self.light = np.frombuffer(bsp.data[o:o + n], np.uint8)
        self.lit = None
        if lit is not None and lit[:4] == b'QLIT':
            self.lit = np.frombuffer(lit[8:], np.uint8)
        else:
            rgb = bspx_lump(bsp.data, b'RGBLIGHTING')       # coloured light stored in the BSP (ericw-tools)
            if rgb is not None:
                self.lit = np.frombuffer(rgb, np.uint8)
        # face light offsets and styles
        if bsp.version == 'BSP29':
            fdt = np.dtype([('p', '<u2'), ('s', '<u2'), ('fe', '<i4'), ('ne', '<u2'), ('ti', '<u2'), ('st', 'u1', 4), ('lo', '<i4')])
        else:
            fdt = np.dtype([('p', '<i4'), ('s', '<i4'), ('fe', '<i4'), ('ne', '<i4'), ('ti', '<i4'), ('st', 'u1', 4), ('lo', '<i4')])
        fa = np.frombuffer(bsp.lump(7), dtype=fdt)
        self.lo = fa['lo'].astype(np.int64)
        self.styles = fa['st']
        self.ext = []
        for f, w in enumerate(bsp.face_polys):
            v = bsp.texinfo_vecs[int(bsp.face_texinfo[f])]
            if len(w) < 3:
                self.ext.append(None); continue
            s = w @ v[0][:3] + v[0][3]; t = w @ v[1][:3] + v[1][3]
            smin = math.floor(s.min() / 16.0); tmin = math.floor(t.min() / 16.0)
            sw = math.ceil(s.max() / 16.0) - smin + 1; th = math.ceil(t.max() / 16.0) - tmin + 1
            self.ext.append((smin, tmin, sw, th))
        self.scale = scale

    def sample(self, f, P):
        """RGB 0..255 (Quake's lightmap value, 128 = the texture as it is) at points P (k,3) on face f"""
        if self.ext[f] is None:
            return None
        if self.lo[f] < 0 or self.styles[f][0] == 255:
            # no lightmap: the light tools leave out faces that are completely dark, and Quake draws them black
            return np.zeros((len(P), 3))
        smin, tmin, sw, th = self.ext[f]
        v = self.b.texinfo_vecs[int(self.b.face_texinfo[f])]
        s = (P @ v[0][:3] + v[0][3]) / 16.0 - smin
        t = (P @ v[1][:3] + v[1][3]) / 16.0 - tmin
        s = np.clip(s, 0, sw - 1); t = np.clip(t, 0, th - 1)
        s0 = np.floor(s).astype(int); t0 = np.floor(t).astype(int)
        s1 = np.minimum(s0 + 1, sw - 1); t1 = np.minimum(t0 + 1, th - 1)
        fs = (s - s0)[:, None]; ft = (t - t0)[:, None]
        # every light style of the face at full strength, added up (lights shown steady, as the player's ezQuake
        # shows them on QuakeWorld servers); each style's map follows the previous one in the lighting lump
        n = sw * th
        L = None
        for k in range(4):
            if self.styles[f][k] == 255:
                break
            o = self.lo[f] + k * n
            if self.lit is not None:
                m = self.lit[o * 3:o * 3 + n * 3].reshape(th, sw, 3).astype(np.float64)
            else:
                m = np.repeat(self.light[o:o + n].reshape(th, sw, 1).astype(np.float64), 3, axis=2)
            L = m if L is None else L + m
        c = (L[t0, s0] * (1 - fs) * (1 - ft) + L[t0, s1] * fs * (1 - ft) + L[t1, s0] * (1 - fs) * ft + L[t1, s1] * fs * ft)
        return c * self.scale


def bspx_lump(data, name):
    """a lump of the BSPX extension block that follows the standard lumps, or None"""
    if data[:4] in (b'BSP2', b'2PSB'):
        base = 4
    else:
        base = 4
    lumps = [struct.unpack_from('<ii', data, base + 8 * i) for i in range(15)]
    end = (max(o + n for o, n in lumps) + 3) & ~3
    if data[end:end + 4] != b'BSPX':
        return None
    n = struct.unpack_from('<i', data, end + 4)[0]
    for i in range(n):
        nm, o, ln = struct.unpack_from('<24sii', data, end + 8 + i * 32)
        if nm.split(b'\0')[0] == name:
            return data[o:o + ln]
    return None


def face_finder(bsp):
    """faces by plane: (plane index, side) -> list of (face, polygon ccw around the face normal, normal)"""
    by_plane = {}
    for f, w in enumerate(bsp.face_polys):
        if len(w) < 3:
            continue
        p = int(bsp.face_plane[f])
        n = bsp.plane_n[p] * (1 if bsp.face_side[f] == 0 else -1)
        c = np.zeros(3)
        for i in range(1, len(w) - 1):
            c += np.cross(w[i] - w[0], w[i + 1] - w[0])
        poly = w if c @ n >= 0 else w[::-1].copy()
        by_plane.setdefault(p, []).append((f, poly, n))
    return by_plane


def inside_convex(P, poly, n, tol=0.6):
    ok = np.ones(len(P), bool)
    for i in range(len(poly)):
        e = poly[(i + 1) % len(poly)] - poly[i]
        en = np.cross(e, n); ln = np.linalg.norm(en)
        if ln < 1e-9:
            continue
        ok &= ((P - poly[i]) @ (en / ln)) <= tol
    return ok


_W = {}


def _init(item, profile, scale, bspf, W, H):
    b = Build(item, profile)
    q = b.bsp
    fs = GameFS(inv.sources_for(b.qroot, b.it))
    lit = fs.read('maps/%s.lit' % b.it['map'])
    by_plane = face_finder(q)
    plane_keys = list(by_plane.keys())
    vt, idx, su = read_surfaces(bspf)
    QL_ = QuakeLight(q, lit, scale)
    faces = []
    grid = {}
    for p_, lst in by_plane.items():
        for f, poly, fn in lst:
            k = len(faces)
            faces.append((f, poly, fn, float(fn @ poly[0])))
            lo = np.floor((poly.min(0) - 2) / 64.0).astype(int); hi = np.floor((poly.max(0) + 2) / 64.0).astype(int)
            for x in range(lo[0], hi[0] + 1):
                for y in range(lo[1], hi[1] + 1):
                    for z in range(lo[2], hi[2] + 1):
                        grid.setdefault((x, y, z), []).append(k)
    _W.update(faces=faces, grid=grid)
    _W.update(q=q, QL=QL_, by_plane=by_plane, plane_keys=plane_keys,
              pn_all=q.plane_n[plane_keys], pd_all=q.plane_d[plane_keys], vt=vt, idx=idx, su=su, W=W, H=H)


def _tri(t):
    q = _W['q']; QL = _W['QL']; by_plane = _W['by_plane']; plane_keys = _W['plane_keys']
    pn_all = _W['pn_all']; vt = _W['vt']; W = _W['W']; H = _W['H']
    X = vt['xyz'][t].astype(np.float64)
    UV = vt['lm'][t, 0].astype(np.float64) * [W, H] - 0.5          # pixel-centre coordinates
    n = np.cross(X[1] - X[0], X[2] - X[0]); ln = np.linalg.norm(n)
    if ln < 1e-9:
        return None
    n /= ln
    vn = vt['n'][t].astype(np.float64).sum(0)          # the surface's own normal gives the facing
    if vn @ n < 0:
        n = -n
    # Quake faces near the triangle that lie in its plane and face the same way
    lo = np.floor((X.min(0) - 2) / 64.0).astype(int); hi = np.floor((X.max(0) + 2) / 64.0).astype(int)
    ks = set()
    for gx in range(lo[0], hi[0] + 1):
        for gy in range(lo[1], hi[1] + 1):
            for gz in range(lo[2], hi[2] + 1):
                ks.update(_W['grid'].get((gx, gy, gz), ()))
    c0 = X.mean(0)
    faces = [(f, poly, fn) for f, poly, fn, fd in (_W['faces'][k] for k in ks)
             if fn @ n > 0.995 and abs(fn @ c0 - fd) < 1.0]
    if not faces:
        return None
    x0, y0 = np.floor(UV.min(0) - 1).astype(int); x1, y1 = np.ceil(UV.max(0) + 1).astype(int)
    x0, y0 = max(x0, 0), max(y0, 0); x1, y1 = min(x1, W - 1), min(y1, H - 1)
    if x1 < x0 or y1 < y0:
        return None
    gx, gy = np.meshgrid(np.arange(x0, x1 + 1), np.arange(y0, y1 + 1))
    G = np.stack([gx.ravel(), gy.ravel()], 1).astype(np.float64)
    A = UV[1] - UV[0]; B = UV[2] - UV[0]
    den = A[0] * B[1] - A[1] * B[0]
    if abs(den) < 1e-9:
        return None
    R = G - UV[0]
    l1 = (R[:, 0] * B[1] - R[:, 1] * B[0]) / den; l2 = (A[0] * R[:, 1] - A[1] * R[:, 0]) / den; l0 = 1 - l1 - l2
    # luxels whose centre is in the triangle, or within a luxel of it (edge padding)
    pad = 1.0 / max(np.linalg.norm(A), np.linalg.norm(B), 1e-6)
    sel = (l0 > -pad) & (l1 > -pad) & (l2 > -pad)
    if not sel.any():
        return None
    G = G[sel].astype(int); L = np.stack([l0[sel], l1[sel], l2[sel]], 1)
    P = L @ X
    col = np.full((len(P), 3), np.nan)
    for tol in (0.6, 8.0):                  # inside a face first; then a face a few units away (seams, edges)
        for f, poly, fn in faces:
            todo = np.isnan(col[:, 0])
            if not todo.any():
                break
            ins = todo & inside_convex(P, poly, fn, tol=tol)
            if ins.any():
                c = QL.sample(f, P[ins])
                if c is not None:
                    col[ins] = c
    got = ~np.isnan(col[:, 0])
    inner_all = L.min(1) > -1e-6
    inner = got & inner_all
    holes = G[inner_all & ~got]
    return G[got], col[got], inner[got], holes


def _surfaces(ids):
    """lightmap luxels of a list of surfaces: [(surface, page, pixels, colours, inner)]"""
    out = []
    su = _W['su']; idx = _W['idx']
    for si in ids:
        s = su[si]
        tri = idx[s['fi']:s['fi'] + s['ni']].reshape(-1, 3) + s['fv']
        for t in tri:
            r = _tri(t)
            if r is not None and (len(r[0]) or len(r[3])):
                out.append((si, int(s['lmnum'][0])) + r)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('item'); ap.add_argument('--profile', default='classic')
    ap.add_argument('--scale', type=float, default=1.0, help='brightness factor on Quake light values')
    ap.add_argument('--workers', type=int, default=max(1, min(6, (os.cpu_count() or 2) - 2)))
    a = ap.parse_args()
    b = Build(a.item, a.profile)
    cfg = load_cfg()
    exe = rp(cfg.get('devoq3map2', 'work/bin/mapcompiler.exe'))
    bspf = os.path.join(b.stage, 'maps', b.mapname + '.bsp')
    base = ['-game', 'ja', '-fs_basepath', os.path.dirname(b.stage), '-fs_game', os.path.basename(b.stage), '-fs_nohomepath']
    lmdir = os.path.join(b.stage, 'maps', b.mapname)
    for f in glob.glob(os.path.join(lmdir, 'lightmap_*.tga')):
        os.remove(f)
    subprocess.run([exe, '-export'] + base + [bspf], cwd=os.path.dirname(exe), capture_output=True)
    pages = sorted(glob.glob(os.path.join(lmdir, 'lightmap_*.tga')))
    if not pages:
        raise SystemExit('no lightmaps exported')
    # the exported TGA pages are upside down compared with the BSP's lightmap rows (which the vertex lightmap
    # coordinates refer to): flip them on reading and back on writing
    imgs = [np.asarray(Image.open(p).convert('RGB'))[::-1].astype(np.float64).copy() for p in pages]
    H, W = imgs[0].shape[:2]
    filled = [np.zeros((H, W), bool) for _ in pages]
    vt, idx, su = read_surfaces(bspf)
    ids = [i for i, s in enumerate(su) if 0 <= int(s['lmnum'][0]) < len(imgs) and s['type'] in (1, 3)]
    chunks = [ids[k::a.workers * 4] for k in range(a.workers * 4)]
    results = []
    if a.workers > 1:
        from concurrent.futures import ProcessPoolExecutor
        with ProcessPoolExecutor(a.workers, initializer=_init, initargs=(a.item, a.profile, a.scale, bspf, W, H)) as ex:
            for r in ex.map(_surfaces, chunks):
                results += r
    else:
        _init(a.item, a.profile, a.scale, bspf, W, H)
        for c in chunks:
            results += _surfaces(c)
    results.sort(key=lambda r: r[0])
    done = 0
    holes = [np.zeros((H, W), bool) for _ in pages]
    for si, lm, G, col, inner, hl in results:
        if len(hl):
            holes[lm][hl[:, 1], hl[:, 0]] = True
    for si, lm, G, col, inner, hl in results:
        img = imgs[lm]; fl = filled[lm]
        if not len(G):
            continue
        # luxels inside a triangle always take the value; padding luxels only where nothing else wrote one
        pad = G[~inner]; padc = col[~inner]
        keep = ~fl[pad[:, 1], pad[:, 0]]
        img[pad[keep][:, 1], pad[keep][:, 0]] = np.clip(padc[keep], 0, 255)
        fl[pad[keep][:, 1], pad[keep][:, 0]] = True
        gi = G[inner]
        img[gi[:, 1], gi[:, 0]] = np.clip(col[inner], 0, 255)
        fl[gi[:, 1], gi[:, 0]] = True
        done += len(G)
    # luxels of a surface with no Quake face under them (seams between faces): the average of filled neighbours,
    # grown a few steps; never left with the compiler's own light
    left = 0
    for img, fl, hl in zip(imgs, filled, holes):
        need = hl & ~fl
        for _ in range(6):
            if not need.any():
                break
            acc = np.zeros_like(img); cnt = np.zeros(fl.shape)
            for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1), (-1, -1), (1, 1), (-1, 1), (1, -1)):
                sf = np.roll(np.roll(fl, dy, 0), dx, 1); si_ = np.roll(np.roll(img, dy, 0), dx, 1)
                acc += si_ * sf[..., None]; cnt += sf
            grow = need & (cnt > 0)
            img[grow] = acc[grow] / cnt[grow][:, None]
            fl |= grow; need &= ~grow
        left += int(need.sum())
    for p, img in zip(pages, imgs):
        Image.fromarray(img[::-1].astype(np.uint8), 'RGB').save(p)
    r = subprocess.run([exe, '-import'] + base + [bspf], cwd=os.path.dirname(exe), capture_output=True, text=True, errors='replace')
    rep = b.report()
    lit_kind = 'coloured' if (b.bsp and QuakeLight(b.bsp, GameFS(inv.sources_for(b.qroot, b.it)).read('maps/%s.lit' % b.it['map'])).lit is not None) else 'white'
    rep['quake_lightmaps'] = {'luxels': done, 'scale': a.scale, 'pages': len(pages), 'light': lit_kind, 'import_exit': r.returncode}
    b.save_report(rep)
    rep['quake_lightmaps']['luxels_without_quake_face'] = left
    b.save_report(rep)
    log('Quake light (%s) written into %d luxels on %d pages (%d luxels left without a Quake face); import exit %d'
        % (lit_kind, done, len(pages), left, r.returncode))


if __name__ == '__main__':
    main()
