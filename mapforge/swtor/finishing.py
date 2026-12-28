"""Apply Studio material and legacy effect corrections to the package stream only."""
import re, struct
from . import displays
EVENT = re.compile('planet_transition|hyperspace|^cin[e_]|cinematic|_cin_|warp_', re.I)
MOST = 48
LONG = 8000

def materials(names, read, cooked=True):
    T = [n for n in names if n.endswith('.shader')]
    new = {}
    done = []
    D = {}
    for n in T:
        D.update({a.lower(): b for a, b in re.findall('(?m)^(textures/\\S+)[ \\t]*\\r?\\n\\{(.*?)\\n\\}', read(n).decode('latin-1'), re.S)})
    want = {}
    for a, b in (D.items() if cooked else []):
        if a.endswith('_tw') or '$lightmap' in b or 'nodraw' in b:
            continue
        st = [s for s in re.findall('\\{(.*?)\\}', b, re.S)]
        if not st:
            continue
        m = re.search('(?i)blendFunc\\s+(GL_DST_COLOR\\s+GL_ZERO|GL_ONE\\s+GL_ONE|add|filter)\\b', st[0])
        im = re.search('(?im)^\\s*(?:map|clampmap)\\s+(\\S+)', st[0])
        if m and im and (a + '_tw' in D) and ('{' in D[a + '_tw']) and (not re.search('(?i)GL_DST_COLOR\\s+GL_ZERO|GL_ONE\\s+GL_ONE', re.findall('\\{(.*?)\\}', D[a + '_tw'], re.S)[0])):
            want[a + '_tw'] = (' '.join(m[1].split()), im[1])
    dark = {a for a, b in D.items() if a.endswith('_tw') and 'console_large_screen' in a and ('$whiteimage' in b)}
    for n in T:
        s = read(n).decode('latin-1')

        def rep(m):
            k = m[1].lower()
            if k not in want:
                return m[0]
            f, i = want[k]
            done.append((k.split('/')[-1], f))
            return '%s\n{\n\tqer_editorimage %s\n\tsurfaceparm nolightmap\n\tsurfaceparm trans\n\tpolygonOffset\n\t{\n\t\tmap %s\n\t\tblendFunc %s\n\t\trgbGen identity\n\t}\n}' % (m[1], i, i, f)
        t = re.sub('(?m)^(textures/\\S+)[ \\t]*\\r?\\n\\{(.*?)\\n\\}', rep, s, flags=re.S)
        if t != s:
            new[n] = t.encode('latin-1')
    for n in names:
        if n.endswith('.tworld') and (want or dark):
            b = bytearray(read(n))
            if len(b) < 112 or b[:8] != b'TWLD\x02\x00\x00\x00':
                continue
            count = struct.unpack_from('<I', b, 8)[0]
            if 112 + 80 * count > len(b):
                raise ValueError("Truncated world materials")
            c = 0
            for i in range(count):
                o = 112 + 80 * i
                k = bytes(b[o:o + 64]).split(b'\x00')[0].decode('latin-1').lower()
                if k in dark and struct.unpack_from('<f', b, o + 64)[0] > 0.5:
                    struct.pack_into('<3f', b, o + 64, 0.05, 0.06, 0.08)
                    c += 1
                    done.append((k.split('/')[-1], 'no picture: dark'))
                if bytes(b[o:o + 64]).split(b'\x00')[0].decode('latin-1').lower() in want:
                    struct.pack_into('<I', b, o + 76, struct.unpack_from('<I', b, o + 76)[0] | 33)
                    c += 1
            new.update({n: bytes(b)} if c else {})
            print('materials in the .tworld', c)
    R = re.compile('^(textures/\\S+)[ \\t]*\\r?\\n\\{(.*?)^\\}', re.M | re.S)
    for n in names:
        if not n.endswith('.shader'):
            continue
        t = (new.get(n) or read(n)).decode('latin-1')
        B = {m[1]: m[2] for m in R.finditer(t)}

        def first(b):
            s = re.search('^\\t\\{(.*?)^\\t\\}', b, re.M | re.S)
            return s[1] if s else ''

        def fix(m):
            k, b = (m[1], m[2])
            if not k.endswith('_m') or k[:-2] not in B:
                return m[0]
            own, base = (first(b), first(B[k[:-2]]))
            f = re.search('^\\t\\tblendFunc .*$', base, re.M)
            if not f or 'blendFunc' in own or 'alphaFunc' in own or ('$lightmap' in base):
                return m[0]
            mult = 'GL_DST_COLOR' in f[0] or 'GL_ZERO' in f[0] or 'filter' in f[0]
            new = re.sub('(^\\t\\tmap [^\\r\\n]*)', lambda q: q[1] + '\n' + f[0].rstrip('\r'), own, count=1, flags=re.M)
            if mult:
                new = re.sub('rgbGen \\w+', 'rgbGen identity', new)
            print('  ', k, '|', f[0].strip(), '| identity' if mult else '')
            return m[0].replace(own, new, 1)
        q = displays.correct(R.sub(fix, t))
        if q != t:
            new[n] = q.encode('latin-1')
    return new

def effects(tf, names_in, read, log):
    if read(tf)[:4] != b'TFX1':
        return {}
    d = read(tf)
    nf, n = struct.unpack_from('<2I', d, 4)
    F = [d[12 + 64 * i:76 + 64 * i].split(b'\x00')[0].decode('latin-1') for i in range(nf)]
    if len(d) != 12 + 64 * nf + 36 * n:
        raise ValueError('Invalid TFX placement size')
    R = [list(struct.unpack_from('<6f2H2f', d, 12 + 64 * nf + 36 * i)) for i in range(n)]

    def blocks(t):
        out = []
        dep = 0
        s = 0
        for i, c in enumerate(t):
            if c == '{':
                dep += 1
            elif c == '}':
                dep -= 1
                if not dep:
                    out.append(t[s:i + 1])
                    s = i + 1
        return (out, t[s:])

    def num(b, k, dflt):
        m = re.search('(?m)^\\s*' + k + '\\s+([-\\d.]+)(?:\\s+([-\\d.]+))?', b)
        return max(float(m[1]), float(m[2] or m[1])) if m else dflt
    files = {}
    plan = {}
    rep = []
    for i, f in enumerate(F):
        ds = [r[8] for r in R if r[6] == i]
        dl = max(1.0, min(ds)) if ds else 1000.0
        if EVENT.search(f.split('/')[-1]):
            plan[i] = []
            rep.append(f'left out: {f}, {len(ds)} place(s)')
            continue
        p = 'effects/' + f + '.efx'
        if p not in names_in:
            plan[i] = [(f, None)]
            continue
        B, tail = blocks(read(p).decode('latin-1'))
        parts = [b for b in B if re.search('(?m)^\\s*\\w+\\s*\\{', b)]
        if not parts:
            plan[i] = [(f, None)]
            continue
        lo = [b for b in parts if num(b, 'life', 50) >= LONG and num(b, 'life', 50) > 4 * dl]
        sh = [b for b in parts if b not in lo]
        pl = []
        for name, g, tag in ((f, sh, ''), (f + '_l', lo, 'l')):
            if not g:
                continue
            nm = f if not lo or tag == '' else f[:53] + '_l'
            suffix = 0
            while tag and ('effects/' + nm + '.efx' in names_in or 'effects/' + nm + '.efx' in files):
                suffix += 1
                nm = f[:45] + '_l' + str(suffix)
            life = lambda b: num(b, 'life', 50)
            c = lambda b: num(b, 'count', 1)
            same = lambda b: all((len(v) < 6 or v[:3] == v[3:6] for v in [[float(q) for q in m.split()] for m in re.findall('(?m)^\\s*(?:origin|velocity)\\s+([-\\d. ]+)', b)]))
            nd = max(map(life, g)) if tag and all(map(same, g)) else max(dl, sum((c(b) * life(b) for b in g)) / MOST)
            if tag or (lo and (not tag)):
                files['effects/' + nm + '.efx'] = (''.join(g) + tail).encode('latin-1')
            if tag or nd > dl * 1.01:
                rep.append(f'{nm}: alive {sum((c(b) * life(b) / dl for b in g)):.0f} -> {sum((c(b) * life(b) / nd for b in g)):.0f}, every {dl:.0f} -> {nd:.0f} ms')
            pl.append((nm, nd if tag or nd > dl * 1.01 else None))
        plan[i] = pl
    names = []
    new = []
    for r in R:
        if r[6] not in plan:
            raise ValueError("Invalid effect index")
        for f, dl in plan[r[6]]:
            if f not in names:
                names.append(f)
            q = list(r)
            q[6] = names.index(f)
            if dl:
                q[8] = max(q[8], dl)
                q[9] = min(q[9], q[8] * 0.1)
            new.append(q)
    b = d[:4] + struct.pack('<2I', len(names), len(new)) + b''.join((x.encode('latin-1')[:63].ljust(64, b'\x00') for x in names)) + b''.join((struct.pack('<6f2H2f', *q) for q in new))
    files[tf] = b
    for change in rep:
        log(change)
    return files
