"""The shared collision of NicJK (.theight, .tcol; engine: codemp/qcommon/cm_shared.cpp) for the walk tests: per 512-unit column the triangles' brushes, made when
a trace first comes there. Without the engine's edge bevels: a little fatter at sharp edges, never thinner."""
import numpy as np, collections
from mapforge.swtor.walk import Brushes, EPS, MINS, MAXS, SOLID, CLIP
C = 512.0

class Shared(Brushes):

    def __init__(self, bsp, theight=None, tcol=None, own=True):
        super().__init__(bsp)
        self.own = own
        self.cells = {}
        self.tiles = []
        self.pl = np.zeros((0, 18), '<f4')
        self.sp = np.zeros(0, int)
        T = collections.defaultdict(list)
        if theight:
            b = theight
            assert b[:4] == b'THGT'
            v, nm, nt, nh, nb = np.frombuffer(b, '<u4', 5, 4)
            o = 24
            m = [int(np.frombuffer(b, '<u4', 1, o + 72 * i + 64)[0]) for i in range(nm)]
            o += 72 * nm
            H = np.frombuffer(b, '<f4', nh, o + 76 * nt)
            B = np.frombuffer(b, 'u1', nb, o + 76 * nt + 4 * nh)
            for i in range(nt):
                f = np.frombuffer(b, '<f4', 19, o + 76 * i)
                u = np.frombuffer(b, '<u4', 19, o + 76 * i)
                w, d = (int(u[7]), int(u[8]))
                h = H[u[11]:u[11] + w * d].reshape(w, d)
                hole = None if u[12] == 4294967295 else np.unpackbits(B[u[12]:u[12] + ((w - 1) * (d - 1) + 7) // 8], bitorder='little')[:(w - 1) * (d - 1)].reshape(w - 1, d - 1).astype(bool)
                I, J = np.mgrid[:w, :d]
                P = np.stack([f[0] + I * f[3] + J * f[5], f[1] + I * f[4] + J * f[6], h], -1).astype(float)
                a, bb, c, e = (P[:-1, :-1], P[1:, :-1], P[:-1, 1:], P[1:, 1:])
                ok = ~hole if hole is not None else np.ones((w - 1, d - 1), bool)
                t = np.concatenate([np.stack([a, c, bb], 2)[ok], np.stack([bb, c, e], 2)[ok]])
                n = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])[:, 2]
                t[n < 0] = t[n < 0][:, [0, 2, 1]]
                self.tiles.append((t, m[u[9]], float(f[10]), t.min(1), t.max(1)))
        if tcol:
            b = tcol
            assert b[:4] == b'TCOL'
            v, nm, ns, nv, nt, npl = map(int, np.frombuffer(b, '<u4', 6, 4))
            self.fd, self.wd = map(float, np.frombuffer(b, '<f4', 2, 28))
            o = 36
            self.mc = np.array([np.frombuffer(b, '<u4', 1, o + 72 * i + 64)[0] for i in range(nm)], np.int64)
            o += 72 * nm
            self.shape = np.frombuffer(b, '<u4', ns * 10, o).reshape(-1, 10)
            o += 40 * ns
            self.V = np.frombuffer(b, '<f4', nv * 3, o).reshape(-1, 3).astype(float)
            o += 12 * nv
            r = np.frombuffer(b, np.dtype([('v', '<u4', 3), ('m', '<u2'), ('f', '<u2')]), nt, o)
            self.tv, self.tm = (r['v'].astype(np.int64), r['m'])
            o += 16 * nt
            q = np.frombuffer(b, np.dtype([('s', '<u4'), ('f', '<f4', 18)]), npl, o)
            self.sp, self.pl = (q['s'].astype(int), q['f'].astype(float))
            lo, hi = (np.floor(self.pl[:, 12:14] / C).astype(int), np.floor(self.pl[:, 15:17] / C).astype(int))
            for i in range(npl):
                for x in range(lo[i, 0], hi[i, 0] + 1):
                    for y in range(lo[i, 1], hi[i, 1] + 1):
                        T[x, y].append(i)
        self.at = T

    def cell(self, k):
        if k in self.cells:
            return self.cells[k]
        lo, hi = (np.array(k) * C - 40, np.array(k) * C + C + 40)
        tri = []
        con = []
        dep = []
        ter = []

        def add(t, c, d, g):
            if len(t):
                tri.append(t)
                con.append(np.broadcast_to(c, len(t)))
                dep.append(np.broadcast_to(d, len(t)))
                ter.append(np.full(len(t), g))
        for t, c, d, a, z in self.tiles:
            s = (a[:, :2] <= hi).all(1) & (z[:, :2] >= lo).all(1)
            add(t[s], c, d, True)
        for i in self.at.get(k, ()):
            s = self.shape[self.sp[i]]
            m = self.pl[i, :12].reshape(3, 4)
            v = self.V[s[0]:s[0] + s[1]] @ m[:, :3].T + m[:, 3]
            r = slice(int(s[2]), int(s[2] + s[3]))
            t = v[self.tv[r]]
            j = (t.min(1)[:, :2] <= hi).all(1) & (t.max(1)[:, :2] >= lo).all(1)
            add(t[j], self.mc[self.tm[r]][j], 0.0, False)
        if not tri:
            self.cells[k] = None
            return None
        t = np.concatenate(tri)
        c = np.concatenate(con)
        d = np.concatenate(dep).astype(float)
        g = np.concatenate(ter)
        n = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
        L = np.linalg.norm(n, axis=1)
        ok = (L > 1e-06) & (c & (SOLID | CLIP) != 0)
        t, c, d, g, n = (t[ok], c[ok], d[ok], g[ok], n[ok] / L[ok, None])
        up = np.where(g, n[:, 2] > 0.01, n[:, 2] > 0.5)
        d = np.where(g, d, np.where(up, self.fd if len(self.sp) else 0, self.wd if len(self.sp) else 0))
        back = np.where(up[:, None, None], 0, t - d[:, None, None] * n[:, None])
        low = t[:, :, 2].min(1) - d
        b2 = t.copy()
        b2[:, :, 2] = low[:, None]
        back = np.where(up[:, None, None], b2, back)
        al = np.concatenate([t, back], 1)
        a, z = (al.min(1), al.max(1))
        N = np.zeros((len(t), 11, 3))
        D = np.zeros((len(t), 11))
        for ax in range(3):
            N[:, 2 * ax, ax] = -1
            D[:, 2 * ax] = -a[:, ax]
            N[:, 2 * ax + 1, ax] = 1
            D[:, 2 * ax + 1] = z[:, ax]
        N[:, 6] = n
        D[:, 6] = (n * t[:, 0]).sum(1)
        N[:, 7] = np.where(up[:, None], [0, 0, -1], -n)
        D[:, 7] = (N[:, 7] * back[:, 0]).sum(1)
        for e in range(3):
            p, q = (t[:, e], t[:, (e + 1) % 3])
            s = np.cross(q - p, np.where(up[:, None], [0.0, 0, 1], n))
            l = np.linalg.norm(s, axis=1).clip(1e-09)
            s /= l[:, None]
            s = np.where(l[:, None] < 1e-06, [0, 0, 1.0], s)
            flip = (s * (t[:, (e + 2) % 3] - p)).sum(1) > 0
            s[flip] *= -1
            N[:, 8 + e] = s
            D[:, 8 + e] = np.where(l < 1e-06, 1000000000.0, (s * p).sum(1))
        self.cells[k] = r = (a, z, N, D, c)
        return r

    def trace(self, a, b, mins=MINS, maxs=MAXS, mask=SOLID | CLIP):
        best = super().trace(a, b, mins, maxs, mask) if self.own else (1.0, None, False)
        if best[2]:
            return best
        a, b = (np.asarray(a, float), np.asarray(b, float))
        lo, hi = (np.minimum(a, b) + mins - 1, np.maximum(a, b) + maxs + 1)
        k0, k1 = (np.floor(lo[:2] / C).astype(int), np.floor(hi[:2] / C).astype(int))
        for x in range(k0[0], k1[0] + 1):
            for y in range(k0[1], k1[1] + 1):
                r = self.cell((x, y))
                if r is None:
                    continue
                j = np.flatnonzero((r[0] <= hi).all(1) & (r[1] >= lo).all(1) & (r[4] & mask != 0))
                if not len(j):
                    continue
                N = r[2][j]
                D = r[3][j] - (np.where(N < 0, maxs, mins) * N).sum(-1)
                d1, d2 = (N @ a - D, N @ b - D)
                past = ((d1 > 0) & ((d2 >= EPS) | (d2 >= d1))).any(1)
                out = (d1 > 0).any(1)
                if (~past & ~out).any():
                    return (0.0, None, True)
                with np.errstate(divide='ignore', invalid='ignore'):
                    mv = d1 - d2
                    en = np.where((d1 > d2) & ~((d1 <= 0) & (d2 <= 0)), (d1 - EPS) / mv, -1.0)
                    le = np.where((d1 <= d2) & ~((d1 <= 0) & (d2 <= 0)), (d1 + EPS) / mv, 1.0)
                e, l = (en.max(1), le.min(1))
                h = ~past & (e < l) & (e > -1)
                if h.any():
                    i = np.flatnonzero(h)[e[h].argmin()]
                    if max(0.0, e[i]) < best[0]:
                        best = (max(0.0, float(e[i])), N[i, en[i].argmax()], False)
        return best
