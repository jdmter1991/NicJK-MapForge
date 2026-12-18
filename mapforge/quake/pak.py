"""Read-only access to Quake game data: PACK (.pak) archives, zip (.pk3/.kpf) archives and loose folders.

Everything is opened read-only; nothing in the Quake install is ever written."""
import os, struct, zipfile

class Source:
    """One container of files: a .pak, a zip or a loose folder. Paths are lower-case with forward slashes."""
    def __init__(self, path):
        self.path = path
        self.kind = None
        self.entries = {}   # name -> (offset, size) for pak, zip name for zip, full path for folder
        p = path.lower()
        if os.path.isdir(path):
            self.kind = 'dir'
            for root, _, files in os.walk(path):
                for f in files:
                    full = os.path.join(root, f)
                    self.entries[os.path.relpath(full, path).replace('\\', '/').lower()] = full
        else:
            with open(path, 'rb') as fh:
                magic = fh.read(4)
            if magic == b'PACK':
                self.kind = 'pak'
                with open(path, 'rb') as fh:
                    _, off, ln = struct.unpack('<4sii', fh.read(12))
                    fh.seek(off)
                    data = fh.read(ln)
                for i in range(ln // 64):
                    name, o, s = struct.unpack_from('<56sii', data, i * 64)
                    self.entries[name.split(b'\0')[0].decode('latin-1').replace('\\', '/').lower()] = (o, s)
            elif magic[:2] == b'PK':
                self.kind = 'zip'
                self._zip = zipfile.ZipFile(path)
                for zi in self._zip.infolist():
                    if not zi.is_dir():
                        self.entries[zi.filename.replace('\\', '/').lower()] = zi.filename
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
        if self.kind == 'pak':
            with open(self.path, 'rb') as fh:
                fh.seek(e[0]); return fh.read(e[1])
        if self.kind == 'zip':
            return self._zip.read(e)
        with open(e, 'rb') as fh:
            return fh.read()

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
    paks = sorted([f for f in files if f.lower().startswith('pak') and f.lower().endswith('.pak')],
                  key=lambda f: int(''.join(c for c in f if c.isdigit()) or 0))
    for f in paks:
        out.append(Source(os.path.join(folder, f)))
    for f in sorted(files):
        if f.lower().endswith(('.pk3', '.kpf')) and os.path.isfile(os.path.join(folder, f)):
            try: out.append(Source(os.path.join(folder, f)))
            except Exception: pass
    out.append(Source(folder))
    return out
