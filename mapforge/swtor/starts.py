"""Choose separated, supported starts on the compiled floor before generating routes."""
import math, struct, time, re
from pathlib import Path
import numpy as np
from .walk import Brushes, STEP

def repair(f, *, roof=False, shared=False, at=None, fleet=False, relocate=True, count=32):

    def side(ext):
        p = Path(f).with_suffix(ext)
        return [p.read_bytes() if p.is_file() else None]
    tc, th = (side('.tcol'), side('.theight'))
    B = Brushes(f)
    if (tc[0] or th[0]) and (len(B) < 2000 or shared):
        from .shared_walk import Shared
        B = Shared(f, th[0], tc[0])
    with Path(f).open("rb") as stream:
        d = stream.read(16)
    o, l = struct.unpack_from('<2i', d, 8)
    with Path(f).open("rb") as stream:
        stream.seek(o)
        text = stream.read(l).split(b'\x00')[0].decode('latin-1')
    E = [(m.group(0), dict(re.findall('"([^"]*)" "([^"]*)"', m.group(0)))) for m in re.finditer('\\{.*?\\}\\s*', text, re.S)]
    P = [tuple(map(float, e['origin'].split())) for _, e in E if e.get('classname') == 'NPC_spawner']
    K = 52
    t0 = time.time()
    seen = {}
    todo = []
    G = [tuple(map(float, e['origin'].split())) for _, e in E if e.get('classname', '').startswith('info_player_') and 'origin' in e]
    for p in at or P + G:
        s, n = B.stand(p)
        if s is not None:
            todo.append(s)
    print('brushes', len(B), 'people', len(P), 'that stand on a floor', len(todo))
    key = lambda s: (round(s[0] / K), round(s[1] / K), round(s[2] / 56))
    for s in todo:
        seen[key(s)] = s
    G_ = {k: k for k in seen}

    def top_(k):
        while G_[k] != k:
            G_[k] = G_[G_[k]]
            k = G_[k]
        return k
    if not relocate:
        seen = {}
        todo = []
    i = 0
    Q = list(seen.values())
    while i < len(Q) and len(Q) < 9000 and (time.time() - t0 < 50):
        s = Q[i]
        i += 1
        for dx, dy in ((K, 0), (-K, 0), (0, K), (0, -K)):
            h, _, ins = B.trace(s, s + [0, 0, STEP])
            top = s + [0, 0, 0 if ins else h * STEP]
            h, w, ins = B.trace(top, top + [dx, dy, 0])
            if ins or h < 1:
                if ins:
                    continue
                c = s
                for _ in range(4):
                    h, _n, ins = B.trace(c, c + [0, 0, STEP])
                    u = c + [0, 0, 0 if ins else h * STEP]
                    h, _n, ins = B.trace(u, u + [dx / 4, dy / 4, 0])
                    if ins or h < 1:
                        c = None
                        break
                    u = u + [dx / 4, dy / 4, 0]
                    h, n, ins = B.trace(u, u - [0, 0, STEP * 2 + 10])
                    if ins or n is None or n[2] < 0.7:
                        c = None
                        break
                    c = u - [0, 0, h * (STEP * 2 + 10)]
                if c is None:
                    continue
                k = key(c)
                if k not in seen:
                    seen[k] = c
                    Q.append(c)
                    G_[k] = top_(key(s))
                elif abs(seen[k][2] - c[2]) < 20:
                    G_[top_(k)] = top_(key(s))
                continue
            g = top + [dx, dy, 0]
            h, n, ins = B.trace(g, g - [0, 0, STEP * 2 + 40])
            if ins or n is None or n[2] < 0.7:
                continue
            q = g - [0, 0, h * (STEP * 2 + 40)]
            k = key(q)
            if k not in seen:
                seen[k] = q
                Q.append(q)
                G_[k] = top_(key(s))
            elif abs(seen[k][2] - q[2]) < 20:
                G_[top_(k)] = top_(key(s))
    import collections
    n_ = collections.Counter((top_(key(s)) for s in Q))
    most = max(n_.values()) if n_ else 0
    big = {k for k, v in n_.items() if v >= max(40, most * 0.12)} or set(n_)
    print('areas that hang together', len(n_), 'used', [n_[k] for k in big])
    Q = [s for s in Q if top_(key(s)) in big]
    good = []
    A = np.array(Q) if Q else np.zeros((1, 3))
    t1 = time.time()
    Q0 = len(Q)
    Q = [Q[i] for i in np.random.default_rng(1).permutation(len(Q))]
    for s in Q:
        if time.time() - t1 > 25:
            break
        if any((math.dist(s, p) < 70 for p in P)):
            continue
        f_ = [B.trace(s + [0, 0, 2], s + [0, 0, 2] + np.array([math.cos(t), math.sin(t), 0]) * 900)[0] * 900 for t in np.arange(8) * math.pi / 4]
        if min(f_) < 26:
            continue
        if roof and B.trace(s + [0, 0, 2], s + [0, 0, 1100])[0] >= 1:
            continue
        g = B.trace(s, s - [0, 0, 8])
        if g[1] is None or g[1][2] < 0.95:
            continue
        good.append((s, int(np.argmax(f_)) * 45, max(f_)))
    S = []
    if good:
        c = np.mean([g[0] for g in good], 0)
        S = [max(good, key=lambda g: min(g[2], 600) - 0.3 * math.dist(g[0], c))]
        D = np.array([g[0] for g in good])
        m = np.linalg.norm(D - S[0][0], axis=1)
        while len(S) < count and m.max() > 96:
            j = int(m.argmax())
            S.append(good[j])
            m = np.minimum(m, np.linalg.norm(D - D[j], axis=1))
    print('floor places', Q0, 'in', '%.0f s' % (time.time() - t0), 'from', A.min(0).round(), 'to', A.max(0).round(), 'free', len(good), 'starts', len(S))
    for s, y, r in S:
        print('  %.0f,%.0f,%.0f,%d' % (*s, y), 'sees', round(r))
    keep = [t for t, e in E if not (fleet and e.get('classname') == 'trigger_multiple' and re.fullmatch('swlift[0-9]+', e.get('target', ''))) and (not (S and e.get('classname', '').startswith('info_player_')))]
    if S or len(keep) != len(E):
        has = any((e.get('classname') == 'info_player_start' for t, e in E if t in keep))
        new = ''.join(keep) + ''.join(('{\n"classname" "%s"\n"origin" "%.0f %.0f %.0f"\n"angle" "%d"\n}\n' % ('info_player_start' if not i and (not has) else 'info_player_deathmatch', s[0], s[1], s[2] + 1, y) for i, (s, y, _) in enumerate(S)))
        b = new.encode('latin-1') + b'\x00'
        # The old lump stays readable until the new aligned lump is complete.
        with Path(f).open('r+b') as stream:
            stream.seek(0, 2)
            stream.write(b'\x00' * (-stream.tell() % 4))
            offset = stream.tell()
            stream.write(b + b'\x00' * (-len(b) % 4))
            stream.flush()
            stream.seek(8)
            stream.write(struct.pack('<2i', offset, len(b)))
    return [([round(x), round(y), round(z + 1)], angle) for (x, y, z), angle, _ in S]
