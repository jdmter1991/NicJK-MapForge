"""Run-time corrections to the cooked world's materials (own code; the Studio on disk is not changed).
1. SWTOR's occluder materials only hide rooms behind walls: they are not drawn and cast no shadow (the Studio leaves out whole occluder models, not such parts of a model).
2. A material that has only an added layer (light shafts, neon, glass) is drawn added and unlit, not as a white surface with the layer on top."""
import re
UNLIT = 32
seen = {'added': set()}
TINT = {'holotree': (0.26, 0.3, 0.52)}

def patch(tworld):
    if getattr(tworld, '_nic_fix', None):
        return
    tworld._nic_fix = True
    tworld._SKIP_SHADERS = re.compile(tworld._SKIP_SHADERS.pattern + '|(^|/)[^/]*occluder[^/]*$')
    rs, tf, ts = (tworld.read_shaders, tworld.tw_flags, tworld._tw_shader)

    def read_shaders(path):
        out = rs(path)
        for n, i in out.items():
            if not i['image'] and i['glow'] and (not i['nodraw']) and (not n.endswith('_tw')):
                i.update(image=i['glow'], glow=None, blend=True, alpha=False, added=True)
                seen['added'].add(n)
        return out

    def tw_flags(i):
        return tf(i) | (UNLIT if i.get('added') else 0)

    def tw_shader(name, i):
        if not i.get('added'):
            return ts(name, i)
        return '%s\n{\n\tqer_editorimage %s\n\tsurfaceparm nolightmap\n\tsurfaceparm trans\n\tcull none\n\t{\n\t\tmap %s\n\t\tblendFunc GL_ONE GL_ONE\n\t\trgbGen identity\n\t}\n}\n' % (name, i['image'], i['image'])
    tworld.read_shaders, tworld.tw_flags, tworld._tw_shader = (read_shaders, tw_flags, tw_shader)
    ck = tworld.cook

    def cook(mp, base, *a, **k):
        import struct, os
        r = ck(mp, base, *a, **k)
        p = os.path.join(base, 'maps', os.path.splitext(os.path.basename(mp))[0] + '.tworld')
        with open(p, 'r+b') as f:
            n = struct.unpack('<I', f.read(12)[8:12])[0]
            for i in range(n):
                f.seek(112 + 80 * i)
                m = f.read(64).split(b'\x00')[0].decode('latin-1')
                for w, t in TINT.items():
                    if w in m:
                        f.seek(112 + 80 * i + 64)
                        f.write(struct.pack('<3f', *t))
                        print('tint', m, t, flush=True)
        return r
    tworld.cook = cook

def indoor(tworld, swtormapx, spec):
    """Interiors ("indoor" in the spec): no sun, and the ambient light of the cooked world = the mean of SWTOR's own room lights (area.dat's static light), held between LO and HI."""
    if not spec.get('indoor') or getattr(tworld, '_nic_indoor', None):
        return
    import numpy as np, struct, os
    tworld._nic_indoor = True
    LO, HI = (0.36, 0.7)
    got = {}
    ra = swtormapx.room_ambient

    def room_ambient(*a, **k):
        r = ra(*a, **k)
        got.update(r)
        return r
    swtormapx.room_ambient = room_ambient
    rs = tworld.read_shaders

    def read_shaders(path):
        out = rs(path)
        for i in out.values():
            i['sun'] = None
        return out
    tworld.read_shaders = read_shaders
    ck = tworld.cook

    def cook(mp, base, *a, **k):
        r = ck(mp, base, *a, **k)
        p = os.path.join(base, 'maps', os.path.splitext(os.path.basename(mp))[0] + '.tworld')
        with open(p, 'r+b') as f:
            f.seek(84)
            old = struct.unpack('<3f', f.read(12))
            if got:
                v = np.array(list(got.values())) / 128.0
                m = v.mean(0)
                m = m * min(max(m.max(), LO), HI) / max(m.max(), 1e-06)
                m = np.maximum(m, 0.6 * m.max())
                f.seek(84)
                f.write(struct.pack('<3f', *m))
                print('room lights', len(got), 'mean', v.mean(0).round(3), 'from', v.max(1).min().round(2), 'to', v.max(1).max().round(2), 'ambient', np.round(old, 3), '->', m.round(3), flush=True)
            else:
                print('no room lights, ambient', np.round(old, 3), flush=True)
        return r
    tworld.cook = cook

def sky_walls(tworld, spec):
    """A map with "skyportal" whose outer box was still written in caulk (an area without natural ground, and nothing of it outside the section): the box in the map's own sky."""
    if not spec.get('skyportal') or getattr(tworld, '_nic_sky', None):
        return
    import os
    tworld._nic_sky = True
    ck = tworld.cook

    def cook(mp, base, *a, **k):
        t = open(mp, encoding='latin-1', newline='').read()
        shf = tworld._map_shader_file(base)
        s = open(shf, encoding='latin-1').read() if shf else ''
        m = re.search('^textures/(\\S+/sky)\\s*\\n\\{[^}]*skyParms\\s+env/', s, re.M)
        n = t.count(') system/caulk ')
        if m and '/sky 0 0 0' not in t and (n == 36):
            open(mp, 'w', encoding='latin-1', newline='').write(t.replace(') system/caulk ', ') %s ' % m[1]))
            print('sky walls: the outer box is', m[1], 'now', flush=True)
        else:
            print('sky walls: nothing changed; caulk', n, 'sky', bool(m), flush=True)
        return ck(mp, base, *a, **k)
    tworld.cook = cook

class Layers(tuple):
    """(ids, weights at the height points) as the Studio wants them, with .full = the weights on SWTOR's own finer grid (2w-1 x 2d-1 x layers)."""

def full_weights(blob, w, d, unpack):
    """The layer weights of a terrain patch on their own grid. SWTOR stores them at twice the density of the heights, (2w-1) x (2d-1) points, each one byte per layer (sum 255);
    read as w x d points, as the Studio does, rows of the wrong length make stripes.
    Stored row by row along x ([z][x], the heights are [x][z]): so the layers meet on all 109 shared edges of the Forge's patches (difference 8 of 255, 46 the other way round)."""
    import numpy as np
    u = unpack(blob)
    q = 9 + (12 if u[0] & 8 else 0)
    q += 1 + (w * d + 7 >> 3 if u[q] else 0)
    q += 8 * w + 8 * (d - 2) + 2 * (w - 2) * (d - 2)
    if q >= len(u):
        return None
    n = u[q]
    a, b = (2 * w - 1, 2 * d - 1)
    if q + 1 + n + a * b * n > len(u):
        return None
    F = np.frombuffer(u, np.uint8, a * b * n, q + 1 + n).reshape(b, a, n).transpose(1, 0, 2)
    return F if (F.astype(int).sum(2) == 255).mean() > 0.98 else None

def ground(area, tworld, decompress):
    """1. The ground's texture layers from their real grid. 2. Normals that point up for models without normals of their own (made from faces that had just been turned round: the ground took no sun)."""
    if getattr(tworld, '_nic_ground', None):
        return
    import numpy as np, zlib, gzip
    tworld._nic_ground = True
    hm, bg, ro = (area.heightmap, tworld.bake_grounds, tworld.read_obj)
    n = dict(full=0, left=0, flip=0)

    def unpack(b):
        if b[:1] == b'x':
            return zlib.decompress(b)
        if b[:2] == b'\x1f\x8b':
            return gzip.decompress(b)
        return decompress(b)

    def heightmap(blob):
        r = hm(blob)
        if r is None or r[2] is None:
            return r
        P, t, (ids, W), (w, d) = r
        F = full_weights(blob, w, d, unpack)
        if F is None:
            n['left'] += 1
            return r
        n['full'] += 1
        L = Layers((ids, F[::2, ::2].reshape(w * d, -1).copy()))
        L.full = F
        return (P, t, L, (w, d))

    def bake_grounds(patches, layer, res, tile, log=None):
        out = []
        for p in patches:
            w, d = p['shape']
            g = np.asarray(p['pos'], np.float64).reshape(w, d, 3)
            G = np.zeros((2 * w - 1, 2 * d - 1, 3))
            G[::2, ::2] = g
            G[1::2, ::2] = (g[1:] + g[:-1]) / 2
            G[:, 1::2] = (G[:, 2::2] + G[:, :-2:2]) / 2
            L = p['layers']
            if L is not None:
                F = getattr(L, 'full', None)
                if F is None:
                    k = np.asarray(L[1]).reshape(w, d, -1)
                    F = k.repeat(2, 0)[:2 * w - 1].repeat(2, 1)[:, :2 * d - 1]
                L = (L[0], F.reshape((2 * w - 1) * (2 * d - 1), -1))
            out.append(dict(p, shape=(2 * w - 1, 2 * d - 1), pos=(G * 2).reshape(-1, 3), layers=L))
        r = bg(out, layer, res, tile * 2, log=log)
        print('ground layers: patches with their own grid', n['full'], 'without', n['left'], 'baked', 'no' if r is None else len(r), flush=True)
        if r is None:
            raise RuntimeError('the ground could not be baked with studiotools')
        return r

    def read_obj(path, y_up):
        r = ro(path, y_up)
        if r is None or b'\nvn ' in open(path, 'rb').read():
            return r
        n['flip'] += 1
        print('normals turned up:', n['flip'], flush=True) if n['flip'] == 1 else None
        return (r[0], -r[1], r[2], r[3])
    area.heightmap, tworld.bake_grounds, tworld.read_obj = (heightmap, bake_grounds, read_obj)
