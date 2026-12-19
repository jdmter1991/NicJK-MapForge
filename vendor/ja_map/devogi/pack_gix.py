"""Per-placement vertex light (tools/bake_vertex_gi.cpp, <name>.tgix version 1: bases + 4 bytes per sample) -> what
the renderer loads: <name>.tgix version 2 (bases only) and <name>_gi.dds, an R16 data texture 8192 texels wide with
two texels per sample (first: red + 256 * green, second: blue), values 255 * sqrt( light / 2 ).
  py pack_gix.py <in.tgix (version 1)> <out_dir> <mapname>
The renderer's ordinary textures are limited in size and get resampled above the limit; only its raw 16-bit path
(the one the sun shadow map uses) keeps a large data texture as it is."""
import sys, os, struct
import numpy as np
src, out_dir, mapname = sys.argv[1:4]
f = np.memmap(src, mode="r")
assert bytes(f[:4]) == b"TGX1"
ver, ninst, ns, w = struct.unpack_from("<4I", f, 4)
assert ver == 1 and w == 8192
base = np.frombuffer(f, "<i4", ninst, 20)
D = np.frombuffer(f, np.uint8, ns * 4, 20 + ninst * 4).reshape(-1, 4)
W = 8192; H = (2 * ns + W - 1) // W
t = np.zeros(W * H, "<u2")
t[0:2 * ns:2] = D[:, 0].astype(np.uint16) | (D[:, 1].astype(np.uint16) << 8)
t[1:2 * ns:2] = D[:, 2]
DDSD = 0x1 | 0x2 | 0x4 | 0x1000 | 0x8
hdr = struct.pack("<4sIIIIIII", b"DDS ", 124, DDSD, H, W, W * 2, 0, 1) + b"\0" * 44
hdr += struct.pack("<II4sIIIII", 32, 0x4, b"DX10", 0, 0, 0, 0, 0)
hdr += struct.pack("<IIIII", 0x1000, 0, 0, 0, 0)
hdr += struct.pack("<IIIII", 56, 3, 0, 1, 0)                            # R16_UNORM, 2D
assert len(hdr) == 148
with open(os.path.join(out_dir, mapname + "_gi.dds"), "wb") as o:
    o.write(hdr); o.write(t.tobytes())
with open(os.path.join(out_dir, mapname + ".tgix"), "wb") as o:
    o.write(b"TGX1"); o.write(struct.pack("<4I", 2, ninst, ns, W)); o.write(base.tobytes())
print("samples", ns, "texture", W, "x", H, "placements with samples", int((base >= 0).sum()))
