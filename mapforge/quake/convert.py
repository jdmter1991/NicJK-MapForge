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
        for kk in ('_wateralpha', 'wateralpha', 'alpha'):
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
        # faces of each brush model, by (plane, side)
        self.face_index = {}
        for mi, m in enumerate(bsp.models):
            for f in range(m['firstface'], m['firstface'] + m['numfaces']):
                self.face_index.setdefault((mi, int(bsp.face_plane[f]), int(bsp.face_side[f])), []).append(f)
        self.face_lo = np.array([p.min(axis=0) if len(p) else np.zeros(3) for p in bsp.face_polys])
        self.face_hi = np.array([p.max(axis=0) if len(p) else np.zeros(3) for p in bsp.face_polys])
        self.face_index = {k: np.array(v, np.int64) for k, v in self.face_index.items()}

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
        for contents, poly in model_volumes(b, mi, pad=64.0 if mi == 0 else 1.0):
            liquid = LIQUIDS.get(contents)
            sky = contents == -6
            if mode == 'world' and liquid:
                self.hazards.append((np.array([f[1] for f in poly.faces]), np.array([f[2] for f in poly.faces])))
            sides = []
            liquid_kind = liquid
            matched = []
            for key, n, d, w in poly.faces:
                best = None
                if key is not None:
                    cands = self.face_index.get((mi, key[0], key[1]))
                    if cands is not None:
                        wlo = w.min(axis=0) - 0.1; whi = w.max(axis=0) + 0.1
                        cands = cands[((self.face_lo[cands] <= whi) & (self.face_hi[cands] >= wlo)).all(axis=1)]
                    if cands is not None and len(cands):
                        wc = orient_ccw(w, n)
                        ba = 0.0
                        for f in cands:
                            fp = b.face_polys[f]
                            if len(fp) < 3:
                                continue
                            ar = poly_overlap_area(orient_ccw(fp, n), wc, n)
                            if ar > ba:
                                ba, best = ar, f
                        if ba < 0.5:
                            best = None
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
                sides.append('( %s ) ( %s ) ( %s ) ( ( %s ) ( %s ) ) %s 0 0 0' % (
                    ' '.join(fmt(x) for x in pts[0]), ' '.join(fmt(x) for x in pts[1]), ' '.join(fmt(x) for x in pts[2]),
                    ' '.join('%.9g' % x for x in tm[0]), ' '.join('%.9g' % x for x in tm[1]), shader[len('textures/'):]))
            if len(sides) >= 4:
                out.append('{\nbrushDef\n{\n' + '\n'.join(sides) + '\n}\n}\n')
                self.stats['brushes'] += 1
        return out

    def nonsolid(self, shader, tex):
        ns = shader + '_ns'
        if ns not in self.nonsolid_shaders:
            img = 'textures/%s/%s' % (self.pack, safe_name(tex['name']))
            self.nonsolid_shaders[ns] = ('%s\n{\n\tqer_editorimage %s\n\tsurfaceparm nonsolid\n\t{\n\t\tmap $lightmap\n\t}\n'
                                         '\t{\n\t\tmap %s\n\t\tblendFunc GL_DST_COLOR GL_ZERO\n\t}\n}\n') % (ns, img, img)
        return ns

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
        lines = []
        world = next((x for x in ents_out if x[0]['classname'] == 'worldspawn'), None)
        others = [x for x in ents_out if x[0]['classname'] != 'worldspawn']
        wk = dict(world[0]) if world else {'classname': 'worldspawn'}
        wk.pop('_q1_wad', None)
        lines.append('// entity 0\n{\n' + ''.join('"%s" "%s"\n' % (k, v) for k, v in wk.items()))
        wb = self.brushes_of(0, 'world')
        for mi, mode in world_extra:
            wb += self.brushes_of(mi, mode)
        for i, br in enumerate(wb):
            lines.append('// brush %d\n' % i + br)
        lines.append('}\n')
        for n, (keys, mi, mode) in enumerate(others, 1):
            lines.append('// entity %d\n{\n' % n + ''.join('"%s" "%s"\n' % (k, v) for k, v in keys.items()))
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
