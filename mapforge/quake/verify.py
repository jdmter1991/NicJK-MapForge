"""Check a converted map against its Quake original, face by face.

  python -m mapforge.quake.verify <inventory id> --profile classic|nquake

For every face Quake draws (world and brush entities, without trigger/clip/sky/liquids-from-below), points inside
the face are looked up in the compiled JA BSP: there must be a drawn JA triangle on the same plane with the same
texture, and the texture coordinates there must be the same as Quake's (up to whole texture repeats). The reverse
check samples every drawn JA triangle and looks for a Quake face under it, so extra geometry shows up too.
Writes <map>_verify.json next to the build report."""
import argparse, json, os, struct, collections
import numpy as np

from . import inventory as inv
from .bsp import Bsp
from .build import Build, log
from .textures import safe_name, kind_of


def read_ja_bsp(path):
    d = open(path, 'rb').read()
    assert d[:4] == b'RBSP', 'not a JA BSP'
    lumps = [struct.unpack_from('<ii', d, 8 + 8 * i) for i in range(18)]
    o, n = lumps[1]
    shaders = [d[o + i * 72:o + i * 72 + 64].split(b'\0')[0].decode('latin-1').lower() for i in range(n // 72)]
    o, n = lumps[10]
    vt = np.frombuffer(d[o:o + n], dtype=np.dtype([('xyz', '<f4', 3), ('st', '<f4', 2), ('lm', '<f4', 8), ('n', '<f4', 3), ('c', 'u1', 16)]))
    o, n = lumps[11]
    idx = np.frombuffer(d[o:o + n], '<i4')
    o, n = lumps[13]
    sd = np.dtype([('shader', '<i4'), ('fog', '<i4'), ('type', '<i4'), ('fv', '<i4'), ('nv', '<i4'), ('fi', '<i4'), ('ni', '<i4'),
                   ('rest', 'u1', 148 - 28)])
    su = np.frombuffer(d[o:o + n], dtype=sd)
    tris, tst, tsh = [], [], []
    for s in su:
        if s['type'] not in (1, 3):          # planar and triangle soup (meta surfaces)
            continue
        ii = idx[s['fi']:s['fi'] + s['ni']].reshape(-1, 3) + s['fv']
        tris.append(vt['xyz'][ii]); tst.append(vt['st'][ii]); tsh.append(np.full(len(ii), s['shader']))
    return shaders, np.concatenate(tris).astype(np.float64), np.concatenate(tst).astype(np.float64), np.concatenate(tsh)


class TriIndex:
    CELL = 64.0

    def __init__(self, T):
        self.T = T
        lo = T.min(1); hi = T.max(1)
        self.g = collections.defaultdict(list)
        a = np.floor(lo / self.CELL).astype(int); b = np.floor(hi / self.CELL).astype(int)
        for k in range(len(T)):
            for x in range(a[k, 0], b[k, 0] + 1):
                for y in range(a[k, 1], b[k, 1] + 1):
                    for z in range(a[k, 2], b[k, 2] + 1):
                        self.g[(x, y, z)].append(k)

    def near(self, p):
        return self.g.get(tuple(np.floor(p / self.CELL).astype(int)), [])


def bary(T, p):
    a, b, c = T[:, 0], T[:, 1], T[:, 2]
    v0 = b - a; v1 = c - a; v2 = p - a
    d00 = (v0 * v0).sum(1); d01 = (v0 * v1).sum(1); d11 = (v1 * v1).sum(1); d20 = (v2 * v0).sum(1); d21 = (v2 * v1).sum(1)
    den = d00 * d11 - d01 * d01
    with np.errstate(divide='ignore', invalid='ignore'):
        v = (d11 * d20 - d01 * d21) / den; w = (d00 * d21 - d01 * d20) / den
    return 1 - v - w, v, w


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('item'); ap.add_argument('--profile', default='classic')
    a = ap.parse_args()
    b = Build(a.item, a.profile)
    q = b.bsp
    shaders, T, ST, SH = read_ja_bsp(os.path.join(b.stage, 'maps', b.mapname + '.bsp'))
    n = np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0]); ln = np.linalg.norm(n, axis=1)
    tool = np.array([any(x in nm for x in ('/caulk', '/skip', '/trigger', 'liquid_hidden', '/origin', '/clip')) for nm in shaders])
    keep = (ln > 1e-6) & ~tool[SH]          # tool surfaces are never drawn
    T, ST, SH, n = T[keep], ST[keep], SH[keep], n[keep] / ln[keep, None]
    idx = TriIndex(T)
    log('JA BSP: %d triangles, %d shaders' % (len(T), len(shaders)))
    ents = q.entities
    skip_models = {int(e['model'][1:]) for e in ents if e.get('model', '').startswith('*') and e.get('classname', '').startswith('trigger_')}
    per_tex = collections.defaultdict(lambda: [0, 0, 0, 0])      # samples, found, same texture, same uv
    miss_examples = []
    vis = [0, 0, 0, 0]                      # visible samples: total, covered, texture, alignment
    vis_reasons = collections.Counter(); vis_ex = []
    visa = [0.0, 0.0, 0.0, 0.0]; vis_reason_area = collections.Counter(); miss_face = collections.Counter()

    def leaf_contents(p):
        node = q.models[0]['headnode']
        while node >= 0:
            pl = int(q.node_plane[node])
            node = int(q.node_children[node][0 if p @ q.plane_n[pl] - q.plane_d[pl] >= 0 else 1])
        return int(q.leaf_contents[-1 - node])
    reasons = collections.Counter(); reason_tex = collections.defaultdict(collections.Counter); uvoff = []
    total_area = 0.0

    def sample(p, pn, tex, k, vecs, want):
        cand = idx.near(p)
        if not cand:
            return 'no JA surface', None
        cand = np.array(cand)
        d = np.abs(((p - T[cand, 0]) * n[cand]).sum(1))
        al = np.abs((n[cand] * pn).sum(1)) > 0.99
        l0, l1, l2 = bary(T[cand], p)
        hits = cand[(d < 1.0) & al & (l0 > -1e-3) & (l1 > -1e-3) & (l2 > -1e-3)]
        if not len(hits):
            return 'no JA triangle', None
        names = [shaders[SH[h]] for h in hits]
        good = [h for h, nm in zip(hits, names) if nm.startswith('textures/' + want)]
        if not good:
            return 'other texture: ' + names[0].split('/')[-1], None
        if k == 'sky':
            return None, None
        best = None
        for h in good:
            l0, l1, l2 = bary(T[[h]], p)
            st = l0[0] * ST[h, 0] + l1[0] * ST[h, 1] + l2[0] * ST[h, 2]
            qs = (p @ vecs[0][:3] + vecs[0][3]) / tex['w']; qt = (p @ vecs[1][:3] + vecs[1][3]) / tex['h']
            ds = abs((st[0] - qs) - round(st[0] - qs)); dt = abs((st[1] - qt) - round(st[1] - qt))
            off = max(ds * tex['w'], dt * tex['h'])
            best = off if best is None else min(best, off)
        if best < 0.6:          # within about half a texel
            return None, None
        return 'uv', best
    for mi, m in enumerate(q.models):
        if mi in skip_models:
            continue
        for f in range(m['firstface'], m['firstface'] + m['numfaces']):
            ti = int(q.face_texinfo[f]); tex = q.textures[int(q.texinfo_tex[ti])]
            k = kind_of(tex['name'])
            if k in ('trigger', 'clip', 'skip'):
                continue
            w = q.face_polys[f]
            if len(w) < 3:
                continue
            pn = q.plane_n[int(q.face_plane[f])] * (1 if q.face_side[f] == 0 else -1)
            c = w.mean(0)
            pts = [c] + [c + 0.6 * (v - c) for v in w]
            fa = 0.5 * np.linalg.norm(sum(np.cross(w[i] - w[0], w[i + 1] - w[0]) for i in range(1, len(w) - 1)))
            wgt = fa / len(pts)
            vecs = q.texinfo_vecs[ti]
            want = '%s/%s' % (b.pack, safe_name(tex['name']))
            for p in pts:
                r = per_tex[tex['name']]
                # visible: the side the face looks at is open air or water/slime (see-through) in the world tree
                front = leaf_contents(p + pn * 0.5) if mi == 0 else -1
                visible = front in (-1, -3, -4) and k != 'sky'
                why, uvd = sample(p, pn, tex, k, vecs, want)
                res = [1, why not in ('no JA surface', 'no JA triangle'), why is None or why == 'uv', why is None]
                r[:] = [a + bb for a, bb in zip(r, res)]
                if visible:
                    vis[:] = [a + bb for a, bb in zip(vis, res)]
                    visa[:] = [a + bb * wgt for a, bb in zip(visa, res)]
                    if why:
                        vis_reason_area[why] += wgt
                        miss_face[(f, mi, tex['name'], why if not why.startswith('other') else 'other')] += wgt
                if why:
                    key = why if not why.startswith('other') else 'other texture'
                    reasons[why] += 1
                    reason_tex[key][tex['name'] + (' -> ' + why.split(': ')[1] if why.startswith('other') else '')] += 1
                    if visible:
                        vis_reasons[why] += 1
                        if len(vis_ex) < 40:
                            vis_ex.append((tex['name'], p.round(1).tolist(), why, round(uvd, 1) if uvd else None))
                    if why == 'uv':
                        uvoff.append(uvd)
    S = np.array(list(per_tex.values())).sum(0)
    # reverse: JA triangles (not tool/sky shaders) whose centre has no Quake face under it
    qidx_t = []
    for mi, m in enumerate(q.models):
        for f in range(m['firstface'], m['firstface'] + m['numfaces']):
            w = q.face_polys[f]
            for k in range(1, len(w) - 1):
                qidx_t.append((w[0], w[k], w[k + 1]))
    QT = np.array(qidx_t)
    qn = np.cross(QT[:, 1] - QT[:, 0], QT[:, 2] - QT[:, 0]); qln = np.linalg.norm(qn, axis=1); ok = qln > 1e-6
    QT, qn = QT[ok], qn[ok] / qln[ok, None]
    qi = TriIndex(QT)
    extra = 0; extra_area = 0.0; checked = 0; extra_ex = []
    extra_vis_area = [0.0]; extra_vis = collections.Counter()
    for h in range(len(T)):
        nm = shaders[SH[h]]
        if any(x in nm for x in ('/caulk', 'liquid_hidden', '/sky', 'trigger', 'noshader')):
            continue
        p = T[h].mean(0)
        checked += 1
        cand = qi.near(p)
        found = False
        if cand:
            cand = np.array(cand)
            d = np.abs(((p - QT[cand, 0]) * qn[cand]).sum(1))
            l0, l1, l2 = bary(QT[cand], p)
            found = bool(((d < 0.25) & (l0 > -1e-3) & (l1 > -1e-3) & (l2 > -1e-3)).any())
        if not found:
            extra += 1
            ar = 0.5 * np.linalg.norm(np.cross(T[h, 1] - T[h, 0], T[h, 2] - T[h, 0]))
            extra_area += ar
            if leaf_contents(p + n[h] * 0.5) in (-1, -3, -4) or leaf_contents(p - n[h] * 0.5) in (-1, -3, -4):
                extra_vis_area[0] += ar
                extra_vis[nm.split('/')[-1]] += ar
            if len(extra_ex) < 20: extra_ex.append((nm, p.round(1).tolist(), round(ar, 1)))
    rep = {'map': b.mapname, 'samples': int(S[0]), 'covered': int(S[1]), 'same_texture': int(S[2]), 'same_uv': int(S[3]),
           'visible_samples': vis[0], 'visible_pct_covered': round(100.0 * vis[1] / max(vis[0], 1), 3),
           'visible_pct_texture': round(100.0 * vis[2] / max(vis[0], 1), 3), 'visible_pct_uv': round(100.0 * vis[3] / max(vis[0], 1), 3),
           'visible_reasons': dict(vis_reasons.most_common(30)),
           'visible_area': round(visa[0]), 'visible_area_pct_covered': round(100.0 * visa[1] / max(visa[0], 1), 3),
           'visible_area_pct_texture': round(100.0 * visa[2] / max(visa[0], 1), 3), 'visible_area_pct_uv': round(100.0 * visa[3] / max(visa[0], 1), 3),
           'visible_missing_faces': [[int(k[0]), int(k[1]), k[2], k[3], round(v), q.face_polys[k[0]].mean(0).round(1).tolist()] for k, v in miss_face.most_common(40)],
           'visible_area_by_reason': {k: round(v) for k, v in vis_reason_area.most_common(30)}, 'visible_examples': vis_ex,
           'pct_covered': round(100.0 * S[1] / S[0], 3), 'pct_texture': round(100.0 * S[2] / S[0], 3), 'pct_uv': round(100.0 * S[3] / S[0], 3),
           'ja_triangles_checked': checked, 'ja_triangles_without_quake_face': extra, 'extra_area': round(extra_area, 1),
           'extra_visible_area': round(extra_vis_area[0]), 'extra_visible_pct': round(100.0 * extra_vis_area[0] / max(visa[0], 1), 3),
           'extra_visible_by_texture': {k: round(v) for k, v in extra_vis.most_common(15)},
           'worst_textures': sorted(([k, v[0], v[0] - v[3]] for k, v in per_tex.items() if v[0] - v[3]), key=lambda x: -x[2])[:20],
           'reasons': dict(reasons.most_common(30)), 'reason_textures': {k: dict(v.most_common(15)) for k, v in reason_tex.items()},
           'uv_off_texels': np.percentile(uvoff, [10, 50, 90, 99]).round(2).tolist() if uvoff else [],
           'miss_examples': miss_examples, 'extra_examples': extra_ex}
    out = os.path.join(b.stage, 'maps', b.mapname + '_verify.json')
    json.dump(rep, open(out, 'w'), indent=1)
    log('faces: %(samples)d samples, covered %(pct_covered).2f%%, same texture %(pct_texture).2f%%, same alignment %(pct_uv).2f%%' % rep)
    log('visible faces: %(visible_samples)d samples, covered %(visible_pct_covered).2f%%, same texture %(visible_pct_texture).2f%%, same alignment %(visible_pct_uv).2f%%' % rep)
    log('visible face AREA: covered %(visible_area_pct_covered).3f%%, same texture %(visible_area_pct_texture).3f%%, same alignment %(visible_area_pct_uv).3f%%' % rep)
    log('JA triangles with no Quake face under them: %d of %d (area %.0f); next to open space: area %.0f = %.3f%% of the visible area'
        % (extra, checked, extra_area, extra_vis_area[0], rep['extra_visible_pct']))


if __name__ == '__main__':
    main()
