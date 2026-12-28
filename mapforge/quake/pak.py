"""Read-only access to Quake game data: PACK (.pak) archives, zip (.pk3/.kpf) archives and loose folders.

Everything is opened read-only; nothing in the Quake install is ever written."""
import os, re, struct, zipfile

MAX_ENTRIES = 262144
MAX_MEMBER = 512 * 1024 * 1024


def canonical(name):
    """Only relative, portable virtual names can cross the importer boundary."""
    name = name.replace('\\', '/').lower()
    if (len(name) > 512 or any(ord(c) < 32 or c in ':*?"<>|' for c in name)
            or any(not part or part.endswith((' ', '.')) or
                   re.fullmatch(r'(con|prn|aux|nul|com\d|lpt\d)(\..*)?', part)
                   for part in name.split('/'))):
        raise ValueError('invalid game path: %r' % name[:80])
    return name

class Source:
    """One container of files: a .pak, a zip or a loose folder. Paths are lower-case with forward slashes."""
    def __init__(self, path):
        self.path = path
        self.kind = None
        self.entries = {}   # name -> (offset, size) for pak, zip name for zip, full path for folder
        p = path.lower()
        if os.path.isdir(path):
            self.kind = 'dir'
            for root, dirs, files in os.walk(path):
                dirs[:] = sorted(d for d in dirs if not os.path.islink(os.path.join(root, d))
                                 and not getattr(os.path, 'isjunction', os.path.islink)(os.path.join(root, d)))
                for f in sorted(files):
                    full = os.path.join(root, f)
                    if os.path.islink(full):
                        continue
                    if len(self.entries) >= MAX_ENTRIES:
                        raise ValueError('too many loose files in ' + path)
                    self.entries[canonical(os.path.relpath(full, path))] = full
        else:
            with open(path, 'rb') as fh:
                magic = fh.read(4)
            if magic == b'PACK':
                self.kind = 'pak'
                with open(path, 'rb') as fh:
                    end = os.fstat(fh.fileno()).st_size
                    if end < 12:
                        raise ValueError('short PACK header')
                    _, off, ln = struct.unpack('<4sii', fh.read(12))
                    if off < 12 or ln < 0 or ln % 64 or ln > 64 * MAX_ENTRIES or off + ln > end:
                        raise ValueError('invalid PACK directory in ' + path)
                    fh.seek(off)
                    data = fh.read(ln)
                for i in range(ln // 64):
                    name, o, s = struct.unpack_from('<56sii', data, i * 64)
                    if o < 0 or s < 0 or o + s > end or s > MAX_MEMBER:
                        raise ValueError('invalid PACK entry %d in %s' % (i, path))
                    self.entries[canonical(name.split(b'\0')[0].decode('latin-1'))] = (o, s)
            elif magic[:2] == b'PK':
                self.kind = 'zip'
                self._zip = zipfile.ZipFile(path)
                if len(self._zip.infolist()) > MAX_ENTRIES:
                    self._zip.close()
                    raise ValueError('too many ZIP entries')
                for zi in self._zip.infolist():
                    if not zi.is_dir():
                        if zi.file_size > MAX_MEMBER or zi.flag_bits & 1:
                            self._zip.close()
                            raise ValueError('oversized or encrypted ZIP entry')
                        self.entries[canonical(zi.filename)] = zi.filename
            else:
                raise ValueError('not a pak/zip: ' + path)

    def names(self):
        return self.entries.keys()

    def size(self, name):
        e = self.entries[name]
        if self.kind == 'pak': return e[1]
        if self.kind == 'zip': return self._zip.getinfo(e).file_size
        return os.path.getsize(e)

    def read(self, name):
        e = self.entries[name]
        size = self.size(name)
        if size > MAX_MEMBER:
            raise ValueError('oversized member: ' + name)
        if self.kind == 'pak':
            with open(self.path, 'rb') as fh:
                fh.seek(e[0])
                data = fh.read(size)
        elif self.kind == 'zip':
            data = self._zip.read(e)
        else:
            with open(e, 'rb') as fh:
                data = fh.read(size)
        if len(data) != size:
            raise ValueError('short read: ' + name)
        return data

    def where(self, name):
        return self.path + ('' if self.kind == 'dir' else '|') + ('' if self.kind == 'dir' else name)


class GameFS:
    """Search path of Sources, later ones override earlier ones (like Quake's own pak order)."""
    def __init__(self, sources):
        self.sources = sources

    def find(self, name):
        name = name.lower()
        for s in reversed(self.sources):
            if name in s.entries:
                return s
        return None

    def read(self, name):
        s = self.find(name)
        return s.read(name.lower()) if s else None

    def exists(self, name):
        return self.find(name) is not None


def game_sources(folder):
    """Sources of one Quake game folder in load order: pak0.pak, pak1.pak, … then *.pk3 (alphabetical), then loose files."""
    out = []
    if not os.path.isdir(folder):
        return out
    files = os.listdir(folder)
    paks = sorted([f for f in files if re.fullmatch(r'pak[0-9]+\.pak', f, re.I)],
                  key=lambda f: (int(f[3:-4]), f))
    for f in paks:
        out.append(Source(os.path.join(folder, f)))
    for f in sorted(files, key=lambda x: (x.lower(), x)):
        if f.lower().endswith(('.pk3', '.kpf')) and os.path.isfile(os.path.join(folder, f)):
            try: out.append(Source(os.path.join(folder, f)))
            except Exception: pass
    out.append(Source(folder))
    return out
