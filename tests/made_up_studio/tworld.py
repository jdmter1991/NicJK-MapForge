import os
import struct

PLACED = []


def cook(map_path, base, y_up=True, log=print):
    """A .tworld with nothing but its instances."""
    rel = "maps/" + os.path.basename(map_path)[:-4] + ".tworld"
    data = struct.pack("<4s7I", b"TWLD", 2, 0, 0, 0, len(PLACED), 0, 0).ljust(112, b"\0")
    for o, m in PLACED:
        rows = [v for i in range(3) for v in (*m[i], o[i])]
        data += struct.pack("<I12f4f", 0, *rows, 0, 0, 0, 1)
    with open(os.path.join(base, *rel.split("/")), "wb") as f:
        f.write(data)
    return {"files": [rel], "stats": {"instances": len(PLACED)}}
