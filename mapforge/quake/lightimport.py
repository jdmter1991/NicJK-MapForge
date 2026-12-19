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


def _sample_styles(self, f, P):
    """[(style, RGB 0..255 at P)] for every light style of face f; [] if Quake left the face unlit"""
    if self.ext[f] is None:
        return None
    if self.lo[f] < 0 or self.styles[f][0] == 255:
        return []
    smin, tmin, sw, th = self.ext[f]
    v = self.b.texinfo_vecs[int(self.b.face_texinfo[f])]
    s = (P @ v[0][:3] + v[0][3]) / 16.0 - smin
    t = (P @ v[1][:3] + v[1][3]) / 16.0 - tmin
    s = np.clip(s, 0, sw - 1); t = np.clip(t, 0, th - 1)
    s0 = np.floor(s).astype(int); t0 = np.floor(t).astype(int)
    s1 = np.minimum(s0 + 1, sw - 1); t1 = np.minimum(t0 + 1, th - 1)
    fs = (s - s0)[:, None]; ft = (t - t0)[:, None]
    n = sw * th
    out = []
    for k in range(4):
        st = int(self.styles[f][k])
        if st == 255:
            break
        o = self.lo[f] + k * n
        if self.lit is not None:
            m = self.lit[o * 3:o * 3 + n * 3].reshape(th, sw, 3).astype(np.float64)
        else:
            m = np.repeat(self.light[o:o + n].reshape(th, sw, 1).astype(np.float64), 3, axis=2)
        c = (m[t0, s0] * (1 - fs) * (1 - ft) + m[t0, s1] * fs * (1 - ft) + m[t1, s0] * (1 - fs) * ft + m[t1, s1] * fs * ft)
        out.append((st, c * self.scale))
    return out


QuakeLight.sample_styles = _sample_styles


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
    got = np.zeros(len(P), bool)
    cols = {}                                # light style -> RGB per luxel (0 where the face lacks the style)
    for tol in (0.6, 8.0):                  # inside a face first; then a face a few units away (seams, edges)
        for f, poly, fn in faces:
            todo = ~got
            if not todo.any():
                break
            ins = todo & inside_convex(P, poly, fn, tol=tol)
            if ins.any():
                ss = QL.sample_styles(f, P[ins])
                if ss is None:
                    continue
                for st, c in ss:
                    if st not in cols:
                        cols[st] = np.zeros((len(P), 3))
                    cols[st][ins] = c
                got |= ins
    inner_all = L.min(1) > -1e-6
    inner = got & inner_all
    holes = G[inner_all & ~got]
    return G[got], {st: c[got] for st, c in cols.items()}, inner[got], holes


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


# lightmaps hold half of Quake's light; the shaders double it again after the texture (textures.DOUBLE_STAGE), so
# the light reaches 4 x the texture before it clips, as Quake's bright light styles need
LIGHTMAP_SCALE = 0.5


def write_style_slots(bspf, extra, slots, npages, W, H):
    """Append the style pages to the BSP's lightmap lump and give the surfaces their style slots: slot k of a
    surface uses its extra page (k, first-slot page) at the same luxel place, so its vertices' slot-k lightmap
    coordinates are the slot-0 ones."""
    if not extra:
        return 0
    d = open(bspf, 'rb').read()
    lumps = [list(struct.unpack_from('<ii', d, 8 + 8 * i)) for i in range(18)]
    data = [bytearray(d[o:o + n]) for o, n in lumps]
    assert W == 128 and H == 128, 'internal lightmap pages are 128 x 128'
    keys = sorted(extra)
    index = {key: npages + i for i, key in enumerate(keys)}
    for key in keys:
        data[14] += np.clip(np.round(extra[key][0]), 0, 255).astype(np.uint8).tobytes()
    vt, idx, su = read_surfaces(bspf)
    SURF, VERT = 148, vt.dtype.itemsize
    lm_off = vt.dtype.fields['lm'][1]
    n = 0
    for si, sts in slots.items():
        if not sts:
            continue
        s = su[si]; lm0 = int(s['lmnum'][0]); base = si * SURF
        for k, st in enumerate(sts, 1):
            if (k, lm0) not in index:
                continue
            data[13][base + 28 + k] = st                                       # lightmapStyles[k]
            struct.pack_into('<i', data[13], base + 36 + 4 * k, index[(k, lm0)])  # lightmapNum[k]
            struct.pack_into('<i', data[13], base + 52 + 4 * k, int(s['lmx'][0]))
            struct.pack_into('<i', data[13], base + 68 + 4 * k, int(s['lmy'][0]))
            for v in range(int(s['fv']), int(s['fv']) + int(s['nv'])):
                struct.pack_into('<2f', data[10], v * VERT + lm_off + 8 * k, *vt['lm'][v, 0])
        n += 1
    out = bytearray(d[:8]) + bytearray(8 * 18)
    for i in range(18):
        while len(out) % 4:
            out.append(0)
        struct.pack_into('<ii', out, 8 + 8 * i, len(out), len(data[i]))
        out += data[i]
    open(bspf, 'wb').write(bytes(out))
    return n


VERTEX_LIGHT_RANGE = 6.0      # vertex colour 255 = 6 x the texture (Quake's summed light reaches ~5x); see convert.translucent


def vertex_light(bsp, lit, bspf, scale=1.0):
    """Quake's light at the vertices of the see-through brush entity surfaces (shaders <name>_aNN_m<model>, drawn
    without a lightmap): written into the BSP vertex colours, which their shader stages use (rgbGen exactVertex)."""
    import re
    d = bytearray(open(bspf, 'rb').read())
    lumps = [struct.unpack_from('<ii', d, 8 + 8 * i) for i in range(18)]
    o, n = lumps[1]
    shaders = [bytes(d[o + i * 72:o + i * 72 + 64]).split(b'\0')[0].decode('latin-1') for i in range(n // 72)]
    want = {}
    for i, sname in enumerate(shaders):
        m = re.search(r'_a\d\d_m(\d+)$', sname)
        if m:
            want[i] = int(m.group(1))
    if not want:
        return 0
    vt, idx, su = read_surfaces(bspf)
    vo = lumps[10][0]; vsize = vt.dtype.itemsize; coff = vt.dtype.fields['c'][1]
    ql = QuakeLight(bsp, lit, scale)
    byplane = face_finder(bsp)
    faces_of = {}
    for mi in set(want.values()):
        m = bsp.models[mi]; lo, hi = m['firstface'], m['firstface'] + m['numfaces']
        faces_of[mi] = [(f, poly, fn, float(fn @ poly[0])) for lst in byplane.values() for f, poly, fn in lst if lo <= f < hi]
    from . import lightstyles
    so = lumps[13][0]
    done = 0
    for si, s in enumerate(su):
        mi = want.get(int(s['shader']))
        if mi is None:
            continue
        per_vert = []
        for k in range(int(s['fv']), int(s['fv']) + int(s['nv'])):
            P = vt['xyz'][k].astype(np.float64); nrm = vt['n'][k].astype(np.float64)
            best = None; bd = 1e9
            for f, poly, fn, fd in faces_of[mi]:
                if fn @ nrm < 0.99 or abs(fn @ P - fd) > 1.5:
                    continue
                if inside_convex(P[None], poly, fn, tol=1.0)[0]:
                    best = f; break
                dd = np.linalg.norm(poly.mean(axis=0) - P)
                if dd < bd:
                    bd = dd; best = f
            ss = ql.sample_styles(best, P[None]) if best is not None else None
            per_vert.append({st: c[0] for st, c in (ss or [])} if ss is not None else {0: np.full(3, 128.0)})
        # the surface's styles: 0 first, then its three strongest others (JA animates vertex colour sets by
        # vertexStyles, the same way as lightmap slots)
        energy = {}
        for pv in per_vert:
            for st, c in pv.items():
                if st != 0:
                    energy[st] = energy.get(st, 0.0) + float(c.sum())
        styles = [0] + [st for st, e in sorted(energy.items(), key=lambda x: -x[1]) if e > 0][:3]
        for slot, st in enumerate(styles):
            d[so + si * 148 + 32 + slot] = st
        for slot in range(len(styles), 4):
            d[so + si * 148 + 32 + slot] = 255
        for vi, pv in enumerate(per_vert):
            k = int(s['fv']) + vi
            for slot, st in enumerate(styles):
                L = pv.get(st, np.zeros(3)) * lightstyles.headroom(st)
                c = np.clip(L / 128.0 / VERTEX_LIGHT_RANGE, 0, 1) * 255
                struct.pack_into('4B', d, vo + k * vsize + coff + 4 * slot, int(round(c[0])), int(round(c[1])), int(round(c[2])), 255)
            done += 1
    open(bspf, 'wb').write(bytes(d))
    return done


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
    from . import lightstyles
    # each surface keeps Quake's style 0 in its first lightmap slot and its three strongest other styles in the
    # other slots; those live on extra pages, at the same place as the first slot's luxels
    energy = {}
    for si, lm, G, cols, inner, hl in results:
        e = energy.setdefault(si, {})
        for st, c in cols.items():
            if st != 0:
                e[st] = e.get(st, 0.0) + float(c.sum())
    slots = {si: [st for st, v in sorted(e.items(), key=lambda x: -x[1]) if v > 0][:3] for si, e in energy.items()}
    extra = {}                                  # (slot, base page) -> (image, filled)

    def page(k, lm):
        if k == 0:
            return imgs[lm], filled[lm]
        if (k, lm) not in extra:
            extra[(k, lm)] = (np.zeros((H, W, 3)), np.zeros((H, W), bool))
        return extra[(k, lm)]

    def fill(img, fl, G, col, inner):
        # luxels inside a triangle always take the value; padding luxels only where nothing else wrote one
        pad = G[~inner]; padc = col[~inner]
        keep = ~fl[pad[:, 1], pad[:, 0]]
        img[pad[keep][:, 1], pad[keep][:, 0]] = np.clip(padc[keep], 0, 255)
        fl[pad[keep][:, 1], pad[keep][:, 0]] = True
        gi = G[inner]
        img[gi[:, 1], gi[:, 0]] = np.clip(col[inner], 0, 255)
        fl[gi[:, 1], gi[:, 0]] = True

    done = 0
    holes = {}
    for si, lm, G, cols, inner, hl in results:
        if len(hl):
            for k in range(1 + len(slots.get(si, []))):
                page(k, lm)
                holes.setdefault((k, lm), np.zeros((H, W), bool))[hl[:, 1], hl[:, 0]] = True
        if not len(G):
            continue
        zero = np.zeros((len(G), 3))
        fill(*page(0, lm), G, cols.get(0, zero) * LIGHTMAP_SCALE, inner)
        for k, st in enumerate(slots.get(si, []), 1):
            fill(*page(k, lm), G, cols.get(st, zero) * (lightstyles.headroom(st) * LIGHTMAP_SCALE), inner)
        done += len(G)
    # luxels of a surface with no Quake face under them (seams between faces): the average of filled neighbours,
    # grown a few steps; never left with the compiler's own light
    left = 0
    for key, hl in holes.items():
        img, fl = page(*key)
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
        if key[0] == 0:
            left += int(need.sum())
    for img, fl in zip(imgs, filled):
        img[~fl] *= LIGHTMAP_SCALE           # the compiler's own light where no Quake face lies, on the same scale
    for p, img in zip(pages, imgs):
        Image.fromarray(img[::-1].astype(np.uint8), 'RGB').save(p)
    r = subprocess.run([exe, '-import'] + base + [bspf], cwd=os.path.dirname(exe), capture_output=True, text=True, errors='replace')
    n_styled = write_style_slots(bspf, extra, slots, len(pages), W, H)
    if n_styled:
        log('light styles: %d surfaces with animated light, %d extra lightmap pages' % (n_styled, len(extra)))
    lit = GameFS(inv.sources_for(b.qroot, b.it)).read('maps/%s.lit' % b.it['map']) if b.bsp else None
    nv = vertex_light(b.bsp, lit, bspf, a.scale) if b.bsp else 0
    if nv:
        log('Quake light at %d vertices of see-through brush entities' % nv)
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
