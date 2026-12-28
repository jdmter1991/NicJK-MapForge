"""Quake 1 BSP reader: BSP29 (id), BSP2 and 2PSB (large-map variants used by modern and rerelease maps).

Only what the converter needs: entities, planes, textures (miptex), texinfo, faces with their polygons, the hull-0
node tree with leaf contents, and the brush models."""
import struct
import numpy as np

CONTENTS = {-1: 'empty', -2: 'solid', -3: 'water', -4: 'slime', -5: 'lava', -6: 'sky', -7: 'origin', -8: 'clip'}

L_ENT, L_PLANES, L_TEX, L_VERTS, L_VIS, L_NODES, L_TEXINFO, L_FACES, L_LIGHT, L_CLIP, L_LEAFS, L_MARK, L_EDGES, L_SURFEDGES, L_MODELS = range(15)


class Bsp:
    def __init__(self, data, name=''):
        self.name = name
        self.data = data
        magic = data[:4]
        if magic == b'BSP2':
            self.version = 'BSP2'
        elif magic == b'2PSB':
            self.version = '2PSB'
        else:
            v = struct.unpack_from('<i', data)[0]
            if v != 29:
                raise ValueError('%s: not a Quake 1 BSP (version %r)' % (name, magic))
            self.version = 'BSP29'
        self.lumps = [struct.unpack_from('<ii', data, 4 + 8 * i) for i in range(15)]
        if any(o < 0 or n < 0 or o + n > len(data) for o, n in self.lumps):
            raise ValueError('BSP lump outside file')
        self._entities()
        self._planes()
        self._textures()
        self._geometry()
        self._tree()
        self._models()

    def lump(self, i):
        o, n = self.lumps[i]
        return self.data[o:o + n]

    # ---- entities
    def _entities(self):
        txt = self.lump(L_ENT).split(b'\0')[0].decode('latin-1')
        self.entities = parse_entities(txt)

    def _planes(self):
        a = np.frombuffer(self.lump(L_PLANES), dtype=np.dtype([('n', '<f4', 3), ('d', '<f4'), ('t', '<i4')]))
        self.plane_n = a['n'].astype(np.float64)
        self.plane_d = a['d'].astype(np.float64)

    def _textures(self):
        b = self.lump(L_TEX)
        self.textures = []      # dicts: name, w, h, pixels (np.uint8 h*w or None), anim
        if not b:
            return
        n = struct.unpack_from('<i', b)[0]
        if n < 0 or n > min(65536, len(b) // 4 - 1):
            raise ValueError('bad miptex count')
        offs = struct.unpack_from('<%di' % n, b, 4)
        for o in offs:
            if o < 0:
                self.textures.append({'name': '', 'w': 16, 'h': 16, 'pixels': None})
                continue
            name, w, h, m0, _, _, _ = struct.unpack_from('<16sII4I', b, o)
            if not (0 < w <= 16384 and 0 < h <= 16384 and w * h <= 67108864):
                raise ValueError('bad miptex dimensions')
            name = name.split(b'\0')[0].decode('latin-1').lower().strip()
            if not name:
                name = 'unnamed%d' % len(self.textures)
            px = None
            if m0 and o + m0 + w * h <= len(b):
                px = np.frombuffer(b, np.uint8, w * h, o + m0).reshape(h, w)
            self.textures.append({'name': name, 'w': w, 'h': h, 'pixels': px})

    def _geometry(self):
        self.verts = np.frombuffer(self.lump(L_VERTS), '<f4').reshape(-1, 3).astype(np.float64)
        ti = np.frombuffer(self.lump(L_TEXINFO), dtype=np.dtype([('v', '<f4', (2, 4)), ('m', '<i4'), ('f', '<i4')]))
        self.texinfo_vecs = ti['v'].astype(np.float64)
        self.texinfo_tex = ti['m'].copy()
        self.texinfo_flags = ti['f'].copy()
        if self.version == 'BSP29':
            ed = np.frombuffer(self.lump(L_EDGES), '<u2').reshape(-1, 2).astype(np.int64)
            fd = np.dtype([('p', '<u2'), ('s', '<u2'), ('fe', '<i4'), ('ne', '<u2'), ('ti', '<u2'), ('st', 'u1', 4), ('lo', '<i4')])
        else:
            ed = np.frombuffer(self.lump(L_EDGES), '<u4').reshape(-1, 2).astype(np.int64)
            fd = np.dtype([('p', '<i4'), ('s', '<i4'), ('fe', '<i4'), ('ne', '<i4'), ('ti', '<i4'), ('st', 'u1', 4), ('lo', '<i4')])
        se = np.frombuffer(self.lump(L_SURFEDGES), '<i4').astype(np.int64)
        fa = np.frombuffer(self.lump(L_FACES), dtype=fd)
        self.face_plane = fa['p'].astype(np.int64)
        self.face_side = fa['s'].astype(np.int64)
        self.face_texinfo = fa['ti'].astype(np.int64)
        self.face_styles = fa['st']
        self.face_light = fa['lo']
        if (np.any(fa['fe'] < 0) or np.any(fa['ne'] < 0) or
                np.any(fa['fe'].astype(np.int64) + fa['ne'] > len(se)) or
                # Edge zero is traditionally reserved. Some qbsps leave it uninitialized.
                np.any(np.abs(se) >= len(ed)) or np.any(ed[np.abs(se)] >= len(self.verts)) or
                np.any(self.face_plane < 0) or np.any(self.face_plane >= len(self.plane_d)) or
                np.any(self.face_texinfo < 0) or np.any(self.face_texinfo >= len(ti))):
            raise ValueError('bad BSP face, vertex or edge reference')
        self.face_polys = []
        for fe, ne in zip(fa['fe'], fa['ne']):
            e = se[fe:fe + ne]
            vi = np.where(e >= 0, ed[np.abs(e), 0], ed[np.abs(e), 1])
            self.face_polys.append(self.verts[vi])

    def _tree(self):
        if self.version == 'BSP29':
            nd = np.dtype([('p', '<i4'), ('c', '<i2', 2), ('mins', '<i2', 3), ('maxs', '<i2', 3), ('ff', '<u2'), ('nf', '<u2')])
            ld = np.dtype([('contents', '<i4'), ('vis', '<i4'), ('mins', '<i2', 3), ('maxs', '<i2', 3), ('fm', '<u2'), ('nm', '<u2'), ('amb', 'u1', 4)])
        elif self.version == '2PSB':
            nd = np.dtype([('p', '<i4'), ('c', '<i4', 2), ('mins', '<i2', 3), ('maxs', '<i2', 3), ('ff', '<u4'), ('nf', '<u4')])
            ld = np.dtype([('contents', '<i4'), ('vis', '<i4'), ('mins', '<i2', 3), ('maxs', '<i2', 3), ('fm', '<u4'), ('nm', '<u4'), ('amb', 'u1', 4)])
        else:
            nd = np.dtype([('p', '<i4'), ('c', '<i4', 2), ('mins', '<f4', 3), ('maxs', '<f4', 3), ('ff', '<u4'), ('nf', '<u4')])
            ld = np.dtype([('contents', '<i4'), ('vis', '<i4'), ('mins', '<f4', 3), ('maxs', '<f4', 3), ('fm', '<u4'), ('nm', '<u4'), ('amb', 'u1', 4)])
        nodes = np.frombuffer(self.lump(L_NODES), dtype=nd)
        self.node_plane = nodes['p'].astype(np.int64)
        c = nodes['c'].astype(np.int64)
        if self.version == 'BSP29':
            # children are signed 16 bit, but large maps store unsigned indices: values above the node count are leafs
            cu = nodes['c'].view('<u2').astype(np.int64).reshape(c.shape)
            nn = len(nodes)
            c = np.where(cu < nn, cu, cu - 65536)   # leaf: -1 - leafindex
        self.node_children = c
        leafs = np.frombuffer(self.lump(L_LEAFS), dtype=ld)
        self.nodes, self.leafs = nodes, leafs
        if (np.any(self.node_plane < 0) or np.any(self.node_plane >= len(self.plane_d)) or
                np.any(c >= len(nodes)) or np.any(c < -len(leafs))):
            raise ValueError('bad BSP node or leaf reference')
        self.leaf_contents = leafs['contents'].astype(np.int64)

    def _models(self):
        md = np.dtype([('mins', '<f4', 3), ('maxs', '<f4', 3), ('org', '<f4', 3), ('head', '<i4', 4), ('vl', '<i4'), ('ff', '<i4'), ('nf', '<i4')])
        m = np.frombuffer(self.lump(L_MODELS), dtype=md)
        self.dmodels = m
        if (not len(m) or np.any(m['ff'] < 0) or np.any(m['nf'] < 0) or
                np.any(m['ff'].astype(np.int64) + m['nf'] > len(self.face_polys)) or
                np.any(m['head'][:, 0] >= len(self.nodes))):
            raise ValueError('bad BSP submodel range')
        self.models = [{'mins': r['mins'].astype(np.float64), 'maxs': r['maxs'].astype(np.float64),
                        'origin': r['org'].astype(np.float64), 'headnode': int(r['head'][0]),
                        'firstface': int(r['ff']), 'numfaces': int(r['nf'])} for r in m]


def parse_entities(txt):
    out = []; cur = None; i = 0; n = len(txt)
    toks = []
    while i < n:
        ch = txt[i]
        if ch.isspace():
            i += 1; continue
        if ch == '/' and txt[i:i + 2] == '//':
            j = txt.find('\n', i); i = n if j < 0 else j; continue
        if ch in '{}':
            toks.append(ch); i += 1; continue
        if ch == '"':
            j = txt.find('"', i + 1)
            if j < 0: j = n
            toks.append(('s', txt[i + 1:j])); i = j + 1; continue
        j = i
        while j < n and not txt[j].isspace() and txt[j] not in '{}"':
            j += 1
        toks.append(('s', txt[i:j])); i = j
    k = 0
    while k < len(toks):
        t = toks[k]
        if t == '{':
            cur = {}; k += 1
        elif t == '}':
            if cur is not None: out.append(cur)
            cur = None; k += 1
        else:
            if cur is not None and k + 1 < len(toks) and isinstance(toks[k + 1], tuple):
                cur[t[1]] = toks[k + 1][1]; k += 2
            else:
                k += 1
    return out
