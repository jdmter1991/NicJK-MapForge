"""Every room of an area that has a file, also those that the first list of area.dat does not hold.  names(sw, d, aid)
Own code: strings of area.dat with their length in front, kept when <name>.dat exists."""
import re, struct

def names(sw, d, aid):
    out = []
    for m in re.finditer(b'[A-Za-z0-9_\\-]{3,120}(?=\\x00)', d):
        s = m.start()
        e = m.end()
        for o in range(s, min(s + 4, e - 2)):
            if o < 4:
                continue
            n, = struct.unpack_from('<I', d, o - 4)
            if n in (e - o, e - o + 1):
                t = d[o:e].decode('latin-1')
                if t not in out and sw.exists(f'/world/areas/{aid}/{t.lower()}.dat'):
                    out.append(t)
                break
    return out

def patch(sw, area, aid):
    """The Studio's room list, completed. For this process only; nothing of the Studio is changed on disk."""
    if getattr(area, '_all', None):
        return
    old = area._all = area.rooms

    def rooms(d):
        L = old(d)
        if not aid:
            return L
        low = {x.lower() for x in L}
        more = [x for x in names(sw, d, aid) if x.lower() not in low and x.lower() != 'area' and (not x.startswith('test_room'))]
        return [x for x in L if x.isprintable()] + more
    area.rooms = rooms
