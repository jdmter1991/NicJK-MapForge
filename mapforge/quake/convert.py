"""Quake 1 BSP → Jedi Academy .map source (brush primitives), materials and entity translation.

The .map that comes out is an ordinary editable Jedi Academy map: every recovered brush keeps the plane it had in
Quake and the texture axes of the face that was drawn on it, written as a brushDef texture matrix so any texture
projection (Quake standard or Valve 220) survives exactly. q3map2 (the MapForge map compiler) then builds the BSP,
vis and lightmaps as for any other JA map."""
import json, math, os
import numpy as np

from .brushes import model_volumes, poly_overlap_area, orient_ccw
from .entities import EntityConverter
from .textures import MaterialBuilder, kind_of, safe_name

LIQUIDS = {-3: 'water', -4: 'slime', -5: 'lava'}


def axis_base(n):
    """q3map2 ComputeAxisBase: the texture plane basis brushDef matrices are relative to"""
    n = np.where(np.abs(n) < 1e-6, 0.0, n)
    roty = -math.atan2(n[2], math.sqrt(n[1] * n[1] + n[0] * n[0]))
    rotz = math.atan2(n[1], n[0])
    tx = np.array([-math.sin(rotz), math.cos(rotz), 0.0])
    ty = np.array([-math.sin(roty) * math.cos(rotz), -math.sin(roty) * math.sin(rotz), -math.cos(roty)])
    return tx, ty


def texmat(n, d, vecs, w, h):
    """brushDef matrix giving the same texture coordinates as Quake texinfo vecs on plane (n, d)"""
    tx, ty = axis_base(n)
    s, t = vecs[0], vecs[1]
    r0 = [s[:3] @ tx / w, s[:3] @ ty / w, (d * (s[:3] @ n) + s[3]) / w]
    r1 = [t[:3] @ tx / h, t[:3] @ ty / h, (d * (t[:3] @ n) + t[3]) / h]
    return r0, r1


def plane_points(n, d, center):
    """three points on the plane, ordered so q3map2's PlaneFromPoints gives normal n"""
    ax = int(np.argmax(np.abs(n)))
    axial = abs(abs(n[ax]) - 1.0) < 1e-9
    c = center - (center @ n - d) * n
    if axial:
        c = np.round(c)
        c[ax] = d * n[ax]
        u = np.zeros(3); u[(ax + 1) % 3] = 1.0
    else:
        up = np.array([0.0, 0.0, 1.0]) if ax != 2 else np.array([1.0, 0.0, 0.0])
        u = up - n * (up @ n); u /= np.linalg.norm(u)
    v = np.cross(u, n)
    S = 128.0
    a = c; b = c + u * S; cc = c + v * S
    # q3map2: normal = (c - a) x (b - a)
    nn = np.cross(cc - a, b - a)
    if nn @ n < 0:
        b, cc = cc, b
    return a, b, cc


def fmt(x):
    if abs(x - round(x)) < 1e-6:
        return '%d' % round(x)
    return ('%.6f' % x).rstrip('0').rstrip('.')


class MapConverter:
    def __init__(self, bsp, pack, profile, out_dir, palette, hd=None, mapname=None, light_scale=1.0, mode='mp', fs=None):
        self.bsp = bsp
        self.pack = pack
        self.profile = profile
        self.out = out_dir
        self.mapname = mapname or bsp.name
        wa = 1.0
        ws = bsp.entities[0] if bsp.entities else {}
        for kk in ('_wateralpha', 'wateralpha'):
            if kk in ws:
                try: wa = float(ws[kk])
                except ValueError: pass
                break
        self.mat = MaterialBuilder(pack, profile, out_dir, palette, hd, mapname=bsp.name, water_alpha=wa)
        self.ents = EntityConverter(mode=mode, light_scale=light_scale)
        self.fs = fs
        self.stats = {'brushes': 0, 'sides': 0, 'textured_sides': 0, 'caulk_sides': 0}
        self.nonsolid_shaders = {}
        self.hazards = []           # liquid volumes (normals, dists)
        self.face_covered = {}      # Quake face -> area reproduced by brush sides
        # faces of each brush model, by (plane, side)
        self.face_index = {}
        for mi, m in enumerate(bsp.models):
            for f in range(m['firstface'], m['firstface'] + m['numfaces']):
                self.face_index.setdefault((mi, int(bsp.face_plane[f]), int(bsp.face_side[f])), []).append(f)
        self.face_lo = np.array([p.min(axis=0) if len(p) else np.zeros(3) for p in bsp.face_polys])
        self.face_hi = np.array([p.max(axis=0) if len(p) else np.zeros(3) for p in bsp.face_polys])
        self.face_index = {k: np.array(v, np.int64) for k, v in self.face_index.items()}
        # brush entities drawn see-through ("alpha" key, as vkQuake/FitzQuake-family engines draw them)
        self.model_alpha = {}
        for e in bsp.entities:
            mk = e.get('model', '')
            if mk.startswith('*') and mk[1:].isdigit():
                try:
                    a = float(e.get('alpha', '0'))
                except ValueError:
                    a = 0.0
                if 0.0 < a < 0.999:
                    self.model_alpha[int(mk[1:])] = a
        self._qlight = None
        self.alpha_light = {}       # (model, texture name) -> mean Quake light 0..255 per channel

    def face_tex(self, f):
        ti = int(self.bsp.face_texinfo[f])
        return int(self.bsp.texinfo_tex[ti]), self.bsp.texinfo_vecs[ti]

    def model_bounds(self, mi):
        m = self.bsp.models[mi]
        return m['mins'].tolist(), m['maxs'].tolist()

    # ---- brushes
    def brushes_of(self, mi, mode):
        """brush texts of brush model mi; mode 'world', 'nonsolid', 'entity', 'trigger'"""
        out = []
        b = self.bsp
        texs = b.textures
        vols = [(c, pp) for c, p0 in model_volumes(b, mi, pad=64.0 if mi == 0 else 1.0) for pp in self.split_by_texinfo(mi, p0)]
        for contents, poly in vols:
            liquid = LIQUIDS.get(contents)
            sky = contents == -6
            if mode == 'world' and liquid:
                self.hazards.append((np.array([f[1] for f in poly.faces]), np.array([f[2] for f in poly.faces])))
            sides = []
            liquid_kind = liquid
            matched = []
            for key, n, d, w in poly.faces:
                best = None
                fs = self._side_faces(mi, key, n, w)
                if fs:
                    best, ba = max(fs, key=lambda x: x[1])
                    for f_, a_ in fs:
                        self.face_covered[f_] = self.face_covered.get(f_, 0.0) + a_
                matched.append(best)
            if liquid:
                for f in matched:
                    if f is not None:
                        tn = texs[self.face_tex(f)[0]]['name']
                        k = kind_of(tn)
                        if k in ('water', 'slime', 'lava', 'teleport'):
                            liquid_kind = k
                            break
            for (key, n, d, w), f in zip(poly.faces, matched):
                center = w.mean(axis=0)
                pts = plane_points(n, d, center)
                shader = None; tm = ([1 / 64, 0, 0], [0, 1 / 64, 0])
                if mode == 'trigger':
                    shader = self.mat.add({'name': 'trigger', 'w': 64, 'h': 64, 'pixels': None}, texs)
                elif sky:
                    tex = None
                    if f is not None:
                        tex = texs[self.face_tex(f)[0]]
                    else:
                        tex = next((t for t in texs if t['name'].startswith('sky')), None)
                    shader = self.mat.add(tex, texs) if tex else 'textures/%s/caulk' % self.pack
                elif f is not None:
                    tix, vecs = self.face_tex(f)
                    tex = texs[tix]
                    k = kind_of(tex['name'])
                    if liquid and k not in ('water', 'slime', 'lava', 'teleport'):
                        shader = None
                    else:
                        shader = self.mat.add(tex, texs)
                        tm = texmat(n, d, vecs, max(tex['w'], 1), max(tex['h'], 1))
                        if mode == 'nonsolid':
                            shader = self.nonsolid(shader, tex)
                        if mi in self.model_alpha:
                            shader = self.translucent(shader, tex, mi)
                if shader is None:
                    if liquid:
                        shader = 'textures/%s/liquid_hidden_%s' % (self.pack, liquid_kind)
                    elif mode == 'nonsolid':
                        shader = self.mat.add({'name': 'skip', 'w': 64, 'h': 64, 'pixels': None}, texs)
                    else:
                        shader = 'textures/%s/caulk' % self.pack
                    self.stats['caulk_sides'] += 1
                else:
                    self.stats['textured_sides'] += 1
                self.stats['sides'] += 1
                # brush models folded into the world (func_wall, func_illusionary, ...) never block visibility in
                # Quake, which keeps them out of the world tree; as detail brushes they don't block it in JA either
                cflags = 134217728 if (mi != 0 and mode in ('world', 'nonsolid')) else 0
                sides.append('( %s ) ( %s ) ( %s ) ( ( %s ) ( %s ) ) %s %d 0 0' % (
                    ' '.join(fmt(x) for x in pts[0]), ' '.join(fmt(x) for x in pts[1]), ' '.join(fmt(x) for x in pts[2]),
                    ' '.join('%.9g' % x for x in tm[0]), ' '.join('%.9g' % x for x in tm[1]), shader[len('textures/'):], cflags))
            if len(sides) >= 4:
                out.append('{\nbrushDef\n{\n' + '\n'.join(sides) + '\n}\n}\n')
                self.stats['brushes'] += 1
        return out

    def _side_faces(self, mi, key, n, w):
        """Quake faces drawn on this side, with their overlap area"""
        if key is None or not isinstance(key[0], (int, np.integer)):
            return []
        cands = self.face_index.get((mi, key[0], key[1]))
        if cands is None:
            return []
        wlo = w.min(axis=0) - 0.1; whi = w.max(axis=0) + 0.1
        cands = cands[((self.face_lo[cands] <= whi) & (self.face_hi[cands] >= wlo)).all(axis=1)]
        out = []
        wc = orient_ccw(w, n)
        for f in cands:
            fp = self.bsp.face_polys[f]
            if len(fp) < 3:
                continue
            ar = poly_overlap_area(orient_ccw(fp, n), wc, n)
            if ar > 0.05:
                out.append((f, ar))
        return out

    def split_by_texinfo(self, mi, poly, depth=0):
        """Split a volume along the edges of the Quake faces on its sides until every side lies under faces of a
        single texinfo (one texture with one alignment), as the original brush faces were"""
        if depth > 24:
            return [poly]
        b = self.bsp
        for key, n, d, w in poly.faces:
            fs = self._side_faces(mi, key, n, w)
            if len({int(b.face_texinfo[f]) for f, _ in fs}) < 2:
                continue
            # cut along an edge of a face of the smallest group, perpendicular to the side
            groups = {}
            for f, ar in fs:
                groups.setdefault(int(b.face_texinfo[f]), []).append((f, ar))
            small = min(groups.values(), key=lambda g: sum(a for _, a in g))
            for f, _ in small:
                fp = orient_ccw(b.face_polys[f], n)
                for i in range(len(fp)):
                    e = fp[(i + 1) % len(fp)] - fp[i]
                    cn = np.cross(e, n)
                    ln_ = np.linalg.norm(cn)
                    if ln_ < 1e-6:
                        continue
                    cn /= ln_
                    cd = cn @ fp[i]
                    dist = w @ cn - cd
                    if dist.max() > 0.05 and dist.min() < -0.05:
                        back, front = poly.split(('cut',), cn, cd)
                        out = []
                        for part in (back, front):
                            if part is not None:
                                out += self.split_by_texinfo(mi, part, depth + 1)
                        return out
        return [poly]

    def bmodel_brushes(self, path, origin):
        """brushes of a separate Quake BSP model (exploding boxes: maps/b_explob.bsp) placed at origin, with
        its own textures in this package's materials"""
        from .bsp import Bsp
        data = self.fs.read(path) if self.fs else None
        if not data:
            self.ents.note(path, 'missing', 'model BSP not found')
            return []
        o = np.array([float(x) for x in origin.split()[:3]])
        sub = Bsp(data, path)
        # move the model to the origin: planes, face polygons, texture offsets, bounds
        sub.plane_d = sub.plane_d + sub.plane_n @ o
        sub.face_polys = [w + o for w in sub.face_polys]
        v = sub.texinfo_vecs.copy()
        v[:, :, 3] -= v[:, :, :3] @ o
        sub.texinfo_vecs = v
        for m in sub.models:
            m['mins'] = m['mins'] + o; m['maxs'] = m['maxs'] + o
        conv = MapConverter.__new__(MapConverter)
        conv.__dict__.update(self.__dict__)
        conv.bsp = sub
        conv.face_index = {}
        for mi, m in enumerate(sub.models):
            for f in range(m['firstface'], m['firstface'] + m['numfaces']):
                conv.face_index.setdefault((mi, int(sub.face_plane[f]), int(sub.face_side[f])), []).append(f)
        conv.face_index = {k: np.array(vv, np.int64) for k, vv in conv.face_index.items()}
        conv.face_lo = np.array([w.min(axis=0) if len(w) else np.zeros(3) for w in sub.face_polys])
        conv.face_hi = np.array([w.max(axis=0) if len(w) else np.zeros(3) for w in sub.face_polys])
        conv.face_covered = {}
        out = conv.brushes_of(0, 'entity')
        self.stats['brushes'] = conv.stats['brushes']
        return out

    def leaf_contents(self, p):
        b = self.bsp
        node = b.models[0]['headnode']
        while node >= 0:
            pl = int(b.node_plane[node])
            node = int(b.node_children[node][0 if p @ b.plane_n[pl] - b.plane_d[pl] >= 0 else 1])
        return int(b.leaf_contents[-1 - node])

    def face_brushes(self, models):
        """Thin non-solid brushes for the visible Quake faces no recovered brush side reproduces: faces of
        non-solid detail (func_detail_illusionary and the like, which leave no volume in the BSP tree) and faces
        whose volume could not carry them. Each brush is the face itself extruded one unit behind it; only the face
        is drawn, with the face's own texture and alignment."""
        b = self.bsp
        texs = b.textures
        out = []
        n_made = 0
        for mi in models:
            m = b.models[mi]
            for f in range(m['firstface'], m['firstface'] + m['numfaces']):
                w = b.face_polys[f]
                if len(w) < 3:
                    continue
                tix, vecs = self.face_tex(f)
                tex = texs[tix]
                k = kind_of(tex['name'])
                if k in ('trigger', 'clip', 'skip', 'sky'):
                    continue
                pn = b.plane_n[int(b.face_plane[f])] * (1 if b.face_side[f] == 0 else -1)
                pd = b.plane_d[int(b.face_plane[f])] * (1 if b.face_side[f] == 0 else -1)
                wc = orient_ccw(w, pn)
                area = 0.0
                for i in range(1, len(wc) - 1):
                    area += 0.5 * np.linalg.norm(np.cross(wc[i] - wc[0], wc[i + 1] - wc[0]))
                if area < 0.5 or area - self.face_covered.get(f, 0.0) < 0.25 * area:
                    continue
                c = wc.mean(axis=0)
                if mi == 0 and self.leaf_contents(c + pn * 0.5) not in (-1, -3, -4):
                    continue                     # faces looking into solid, sky or lava are never seen
                shader = self.nonsolid(self.mat.add(tex, texs), tex)
                if mi in self.model_alpha:
                    shader = self.translucent(shader, tex, mi)
                skip = self.mat.add({'name': 'skip', 'w': 64, 'h': 64, 'pixels': None}, texs)
                planes = [(pn, pd, shader, texmat(pn, pd, vecs, max(tex['w'], 1), max(tex['h'], 1))),
                          (-pn, -(pd - 1.0), skip, None)]
                for i in range(len(wc)):
                    e = wc[(i + 1) % len(wc)] - wc[i]
                    en = np.cross(e, pn)
                    ln_ = np.linalg.norm(en)
                    if ln_ < 1e-6:
                        continue
                    en /= ln_
                    planes.append((en, en @ wc[i], skip, None))
                sides = []
                for n_, d_, sh, tm in planes:
                    pts = plane_points(n_, d_, c)
                    tm = tm or ([1 / 64, 0, 0], [0, 1 / 64, 0])
                    sides.append('( %s ) ( %s ) ( %s ) ( ( %s ) ( %s ) ) %s %d 0 0' % (
                        ' '.join(fmt(x) for x in pts[0]), ' '.join(fmt(x) for x in pts[1]), ' '.join(fmt(x) for x in pts[2]),
                        ' '.join('%.9g' % x for x in tm[0]), ' '.join('%.9g' % x for x in tm[1]), sh[len('textures/'):], 134217728))
                if len(sides) >= 4:
                    out.append('{\nbrushDef\n{\n' + '\n'.join(sides) + '\n}\n}\n')
                    n_made += 1
        self.stats['face_brushes'] = n_made
        return out

    def glow_overlays(self, models):
        """Glowing (luma) faces behind a see-through brush entity: vkQuake draws in high range, so a glowing logo
        behind a 30% curtain stays fully bright. In JA the curtain would dim it; the glow is added once more after
        the curtain by a glow-only face half a unit in front of the original face."""
        if not self.model_alpha:
            return []
        b = self.bsp; texs = b.textures; out = []
        boxes = [(b.models[mi]['mins'] - 32, b.models[mi]['maxs'] + 32) for mi in self.model_alpha]
        for mi in models:
            m = b.models[mi]
            for f in range(m['firstface'], m['firstface'] + m['numfaces']):
                w = b.face_polys[f]
                if len(w) < 3 or not any(((w >= lo) & (w <= hi)).all(axis=1).any() for lo, hi in boxes):
                    continue
                tix, vecs = self.face_tex(f); tex = texs[tix]
                sh = self.mat.add(tex, texs)
                src = self.mat.shaders.get(sh, '')
                if '_luma' not in src:
                    continue
                img = 'textures/%s/%s_luma' % (self.pack, safe_name(tex['name']))
                name = sh + '_glowover'
                self.nonsolid_shaders[name] = ('%s\n{\n\tqer_editorimage %s\n\tsurfaceparm nonsolid\n\tsurfaceparm trans\n'
                                               '\tsurfaceparm nolightmap\n\tsurfaceparm nomarks\n\tsort additive\n\t{\n\t\tmap %s\n'
                                               '\t\tblendFunc GL_ONE GL_ONE\n\t}\n}\n') % (name, img, img)
                pn = b.plane_n[int(b.face_plane[f])] * (1 if b.face_side[f] == 0 else -1)
                pd = b.plane_d[int(b.face_plane[f])] * (1 if b.face_side[f] == 0 else -1)
                wc = orient_ccw(w, pn) + pn * 0.5; pd2 = pd + 0.5
                skip = self.mat.add({'name': 'skip', 'w': 64, 'h': 64, 'pixels': None}, texs)
                # texture matrix of the face moved half a unit along its normal: same s,t at the moved points
                planes = [(pn, pd2, name, texmat(pn, pd2, vecs, max(tex['w'], 1), max(tex['h'], 1))), (-pn, -(pd2 - 0.5), skip, None)]
                for i in range(len(wc)):
                    e = wc[(i + 1) % len(wc)] - wc[i]; en = np.cross(e, pn); ln_ = np.linalg.norm(en)
                    if ln_ < 1e-6:
                        continue
                    en /= ln_; planes.append((en, en @ wc[i], skip, None))
                c = wc.mean(axis=0); sides = []
                for n_, d_, shn, tm in planes:
                    pts = plane_points(n_, d_, c); tm = tm or ([1 / 64, 0, 0], [0, 1 / 64, 0])
                    sides.append('( %s ) ( %s ) ( %s ) ( ( %s ) ( %s ) ) %s %d 0 0' % (
                        ' '.join(fmt(x) for x in pts[0]), ' '.join(fmt(x) for x in pts[1]), ' '.join(fmt(x) for x in pts[2]),
                        ' '.join('%.9g' % x for x in tm[0]), ' '.join('%.9g' % x for x in tm[1]), shn[len('textures/'):], 134217728))
                if len(sides) >= 4:
                    out.append('{\nbrushDef\n{\n' + '\n'.join(sides) + '\n}\n}\n')
        self.stats['glow_overlays'] = len(out)
        return out

    def nonsolid(self, shader, tex):
        """non-solid copy of a shader (same stages: animation, glow, liquids stay as they are)"""
        ns = shader + '_ns'
        if ns not in self.nonsolid_shaders:
            src = self.mat.shaders.get(shader)
            if src:
                body = src[src.index('{'):]
                if 'surfaceparm nonsolid' not in body:
                    body = body.replace('{', '{\n\tsurfaceparm nonsolid', 1)
                self.nonsolid_shaders[ns] = ns + '\n' + body
            else:
                img = 'textures/%s/%s' % (self.pack, safe_name(tex['name']))
                from .textures import DOUBLE_STAGE
                self.nonsolid_shaders[ns] = ('%s\n{\n\tqer_editorimage %s\n\tsurfaceparm nonsolid\n\t{\n\t\tmap $lightmap\n\t}\n'
                                             '\t{\n\t\tmap %s\n\t\tblendFunc %s\n\t}\n%s}\n') % (ns, img, img, self.mat.blend, DOUBLE_STAGE)
        return ns

    def _model_light(self, mi, tname):
        """mean Quake light (0..255 per channel, all styles) over the faces of brush model mi with texture tname"""
        key = (mi, tname)
        if key not in self.alpha_light:
            from .lightimport import QuakeLight
            if self._qlight is None:
                lit = None
                if self.fs is not None:
                    try:
                        lit = self.fs.read('maps/%s.lit' % self.bsp.name)
                    except Exception:
                        lit = None
                self._qlight = QuakeLight(self.bsp, lit)
            b = self.bsp; m = b.models[mi]
            acc = np.zeros(3); wsum = 0.0
            for f in range(m['firstface'], m['firstface'] + m['numfaces']):
                w = b.face_polys[f]
                if len(w) < 3 or b.textures[self.face_tex(f)[0]]['name'] != tname:
                    continue
                c = self._qlight.sample(f, np.vstack([w, w.mean(axis=0)[None]]))
                if c is None:
                    continue
                area = 0.0
                for i in range(1, len(w) - 1):
                    area += 0.5 * np.linalg.norm(np.cross(w[i] - w[0], w[i + 1] - w[0]))
                acc += c.mean(axis=0) * area; wsum += area
            self.alpha_light[key] = acc / wsum if wsum > 0 else np.full(3, 128.0)
        return self.alpha_light[key]

    def translucent(self, shader, tex, mi):
        """see-through copy of a shader for a brush entity with an "alpha" key. Quake draws such faces as
        alpha x (texture x light) over what is behind; a blended stage cannot also multiply by the lightmap, so the
        entity's mean Quake light for this texture goes into the stage colour (rgbGen const)."""
        a = self.model_alpha[mi]
        name = '%s_a%02d_m%d' % (shader, int(round(a * 100)), mi)
        if name in self.nonsolid_shaders:
            return name
        src = self.nonsolid_shaders.get(shader) or self.mat.shaders.get(shader) or ''
        L = self._model_light(mi, tex['name'])
        ratio = np.clip(L / 128.0, 0.0, 2.0)      # Quake light 128 = the texture as it is, 255 = twice as bright
        col = np.minimum(ratio, 1.0)
        over = np.maximum(ratio - 1.0, 0.0) * a   # the overbright part, added in a second pass (rgbGen stops at 1)
        head, stages, depth, cur = [], [], 0, None
        body = src[src.index('{') + 1:src.rindex('}')] if '{' in src else ''
        for line in body.split('\n'):
            t = line.strip()
            if t == '{' and depth == 0:
                depth = 1; cur = []; continue
            if t == '}' and depth == 1:
                depth = 0; stages.append(cur); cur = None; continue
            (cur if depth else head).append(t)
        out_head = [h for h in head if h and not h.startswith('surfaceparm trans')] + ['surfaceparm trans', 'surfaceparm nolightmap']
        out_st = []
        for st in stages:
            txt = ' '.join(st)
            if '$lightmap' in txt or 'GL_DST_COLOR GL_ONE' in txt:     # lightmap and its doubling stage
                continue
            keep = [x for x in st if not x.lower().startswith(('blendfunc', 'rgbgen', 'alphagen', 'depthwrite'))]
            bf = next((x for x in st if x.lower().startswith('blendfunc')), '')
            if 'GL_ONE GL_ONE' in bf:            # glowing pixels (luma), added at the entity's alpha
                keep += ['blendFunc GL_ONE GL_ONE', 'rgbGen const ( %.3f %.3f %.3f )' % (a, a, a)]
            elif any(x.lower().startswith('alphafunc') for x in st):
                keep = [x for x in keep if not x.lower().startswith('alphafunc')]
                keep += ['blendFunc GL_SRC_ALPHA GL_ONE_MINUS_SRC_ALPHA', 'rgbGen const ( %.3f %.3f %.3f )' % tuple(col),
                         'alphaGen const %.3f' % a]
            else:
                # Quake's light per vertex (lightimport writes it into the vertex colours, 255 = 2 x the texture):
                # alpha x texture x light over what is behind, in two passes so the light can reach 2 x
                keep += ['blendFunc GL_SRC_ALPHA GL_ONE_MINUS_SRC_ALPHA', 'rgbGen exactVertex', 'alphaGen const %.3f' % a]
            out_st.append(keep)
            if 'GL_ONE GL_ONE' not in bf and not any(x.lower().startswith('alphafunc') for x in st):
                # vertex colour 255 = VERTEX_LIGHT_RANGE (6) x the texture: the first pass gives 1 share, five
                # additive passes the other five (Quake's summed light is not clipped at 2x in vkQuake)
                base = [x for x in keep if not x.lower().startswith(('blendfunc', 'rgbgen', 'alphagen', 'alphafunc'))]
                for _ in range(5):
                    out_st.append(base + ['blendFunc GL_SRC_ALPHA GL_ONE', 'rgbGen exactVertex', 'alphaGen const %.3f' % a])
        if not out_st:
            img = 'textures/%s/%s' % (self.pack, safe_name(tex['name']))
            out_st = [['map ' + img, 'blendFunc GL_SRC_ALPHA GL_ONE_MINUS_SRC_ALPHA',
                       'rgbGen const ( %.3f %.3f %.3f )' % tuple(col), 'alphaGen const %.3f' % a]]
        txt = name + '\n{\n' + ''.join('\t%s\n' % h for h in out_head)
        for st in out_st:
            txt += '\t{\n' + ''.join('\t\t%s\n' % x for x in st) + '\t}\n'
        self.nonsolid_shaders[name] = txt + '}\n'
        return name

    # ---- whole map
    def convert(self, map_path):
        b = self.bsp
        world_extra = []
        ents_out = []
        for e in b.entities:
            for keys, mi, mode in self.ents.convert(e, self.model_bounds):
                if keys is None:
                    world_extra.append((mi, mode))
                else:
                    ents_out.append((keys, mi, mode))
        # Quake links touching doors (LinkDoors): they open and close as one and share one trigger field.
        # JA does that for doors with the same "team" key.
        doors = [(i, x) for i, x in enumerate(ents_out) if x[0].get('classname') == 'func_door' and x[1] is not None]
        boxes = {i: self.model_bounds(x[1]) for i, x in doors}
        parent = {i: i for i, _ in doors}

        def root(i):
            while parent[i] != i:
                parent[i] = parent[parent[i]]; i = parent[i]
            return i
        for a, xa in doors:
            for c_, xc in doors:
                if c_ <= a or xa[0].get('_q1_link') == '0' or xc[0].get('_q1_link') == '0':
                    continue
                (la, ha), (lc, hc) = boxes[a], boxes[c_]
                if all(la[k] - 1 <= hc[k] + 1 and lc[k] - 1 <= ha[k] + 1 for k in range(3)):   # Quake absmin/absmax: +-1
                    parent[root(a)] = root(c_)
        groups = {}
        for i, _ in doors:
            groups.setdefault(root(i), []).append(i)
        n_team = 0
        for members in groups.values():
            if len(members) > 1:
                n_team += 1
                for i in members:
                    ents_out[i][0]['team'] = 'q1door%d' % n_team
        for _, x in doors:
            x[0].pop('_q1_link', None)
        self.stats['door_teams'] = n_team
        lines = []
        world = next((x for x in ents_out if x[0]['classname'] == 'worldspawn'), None)
        others = [x for x in ents_out if x[0]['classname'] != 'worldspawn']
        wk = dict(world[0]) if world else {'classname': 'worldspawn'}
        wk.pop('_q1_wad', None)
        # Quake light styles the faces use: their JA patterns (lightstyles.py); lightimport fills the style slots
        from .lightimport import QuakeLight
        from . import lightstyles
        used = set(int(x) for x in np.unique(QuakeLight(b).styles) if x != 255)
        wk.update(lightstyles.worldspawn_keys(used))
        self.stats['light_styles'] = sorted(used)
        lines.append('// entity 0\n{\n' + ''.join('"%s" "%s"\n' % (k, v) for k, v in wk.items()))
        wb = self.brushes_of(0, 'world')
        for mi, mode in world_extra:
            wb += self.brushes_of(mi, mode)
        wb += self.face_brushes([0] + [mi for mi, _ in world_extra])
        wb += self.glow_overlays([0] + [mi for mi, _ in world_extra])
        for i, br in enumerate(wb):
            lines.append('// brush %d\n' % i + br)
        lines.append('}\n')
        for n, (keys, mi, mode) in enumerate(others, 1):
            bmodel = keys.pop('_q1_bmodel', None); borg = keys.pop('_q1_origin', None)
            lines.append('// entity %d\n{\n' % n + ''.join('"%s" "%s"\n' % (k, v) for k, v in keys.items()))
            if bmodel:
                for i, br in enumerate(self.bmodel_brushes(bmodel, borg)):
                    lines.append('// brush %d\n' % i + br)
            if mi is not None:
                cls = keys['classname']
                bmode = 'trigger' if cls.startswith('trigger_') else 'entity'
                for i, br in enumerate(self.brushes_of(mi, bmode)):
                    lines.append('// brush %d\n' % i + br)
            lines.append('}\n')
        os.makedirs(os.path.dirname(map_path), exist_ok=True)
        with open(map_path, 'w', encoding='latin-1', newline='\n') as fh:
            fh.write(''.join(lines))
        shader = self.mat.shader_text('\n'.join(self.nonsolid_shaders[k] for k in sorted(self.nonsolid_shaders)))
        return shader
