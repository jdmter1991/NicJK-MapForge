"""Bake a static sun shadow map from a cooked world.
  py bake_sun_shadow.py <game_dir>/taystjk <mapname> [--size 8192] [--bounds x0 y0 z0 x1 y1 z1] [--detail] [--cards <file>]
--cards <file> (tools/billboard_cards.py): the backdrop trees and bushes as the fixed cards they are in the source.
The game turns them towards the camera and stores every vertex on its plant's axis, so without this they cast nothing.
--detail: a second, finer map over part of the world (shadow.detail_box_units = [x0, y0, x1, y1] and
shadow.detail_scale in naboo_config.json): the same sun-space axes and depth as the main map, detail_scale texels
per main texel, over the main-map rectangle that holds the box. Thin casters (balusters, lamp posts, railings)
need it: the main map's texels are several times wider than they are. Writes <mapname>_shadow2.dds and
<mapname>.tshadow2 ("TSH2", version 1, width, height, then the rectangle's origin in main-map texels and the scale).
Reads  <game>/maps/<mapname>.tworld            meshes (detail level 0), placements, materials, sun direction
       <game>/shaders/*.shader, textures       only to find the alpha channel of cutout (alphaFunc) materials
Writes <game>/maps/<mapname>_shadow.dds        R16_UNORM, depth from the sun (0 = nearest), 65535 = nothing
       <game>/maps/<mapname>.tshadow           header with the world -> texel/depth transform and a reduced
                                               copy of the map for CPU lookups (player lighting)

Method: every casting triangle is rasterised by build_tools/shadow_raster.exe (tools/shadow_raster.cpp) at the
centres of shadow.raster_sub x raster_sub sub-cells per texel, and a texel takes the raster_rank-th smallest of its
sub-cells' depths: a caster owns a texel when it covers about half of it, so the edges of shadows are where they
are in the source. Isolated texels that stayed deeper than all eight neighbours are closed afterwards. Blended
materials (water, glass, glow) cast nothing; cutout materials are tested against their texture's alpha. No
Blender involved.
--lattice (or no shadow_raster.exe): the older method. Every triangle is sampled on a barycentric lattice finer
than half a texel and every texel a sample lands in takes the nearest depth. That marks every texel a caster
touches, so shadows come out up to a texel wider on each side (it closed the gaps between balusters), and it
takes hours where the rasteriser takes minutes.
"""
import sys, os, re, struct, time, json, glob
import numpy as np

# WoW copy (wow_work/tools/ja_map/devogi): taken unchanged from devogi_src/tools/naboo/pipeline/bake_sun_shadow.py
# except for where it finds things: the settings come from devogi_config.json (or $DEVOGI_CONFIG) instead of
# naboo_config.json, --tworld <file> reads another world file (wow_bake.py passes one with the non-casting
# materials marked), --out <dir> writes the results there instead of <game>/maps, and the rasteriser is bin/.
t0 = time.time()
game, mapname = sys.argv[1], sys.argv[2]
HERE = os.path.dirname(os.path.abspath(__file__))
_CFG_ALL = json.load(open(os.environ.get("DEVOGI_CONFIG", os.path.join(HERE, "devogi_config.json")), encoding="utf-8"))
TWORLD = sys.argv[sys.argv.index("--tworld") + 1] if "--tworld" in sys.argv else os.path.join(game, "maps", mapname + ".tworld")
OUTDIR = sys.argv[sys.argv.index("--out") + 1] if "--out" in sys.argv else os.path.join(game, "maps")
cfg = _CFG_ALL.get("shadow", {})
SIZE = int(sys.argv[sys.argv.index("--size") + 1]) if "--size" in sys.argv else int(cfg.get("size", 8192))
LOW = int(cfg.get("cpu_size", 1024))
STEP = float(cfg.get("sample_step_texels", 0.5))
MIN_R = float(cfg.get("min_caster_radius_units", 0.0))      # smaller placements (ground scatter) cast nothing

buf = np.memmap(TWORLD, dtype=np.uint8, mode="r")
magic, ver, nmat, nmesh, nsub, ninst, nvert, nidx = struct.unpack_from("<4sIIIIIII", buf, 0)
assert magic == b"TWLD" and ver == 2
sun = np.array(struct.unpack_from("<3f", buf, 60), np.float64); sun /= np.linalg.norm(sun)
o = 112
mats = np.frombuffer(buf, dtype=[("shader", "S64"), ("tint", "<f4", 3), ("flags", "<u4")], count=nmat, offset=o); o += nmat * 80
meshes = np.frombuffer(buf, dtype=[("fv", "<u4"), ("nv", "<u4"), ("fi", "<u4"), ("ni", "<u4"), ("nl", "<u4"), ("lfs", "<u4", 3), ("lns", "<u4", 3),
                                   ("c", "<f4", 3), ("r", "<f4")], count=nmesh, offset=o); o += nmesh * 60
subs = np.frombuffer(buf, dtype=[("mat", "<u4"), ("fi", "<u4"), ("ni", "<u4"), ("res", "<u4")], count=nsub, offset=o); o += nsub * 16
insts = np.frombuffer(buf, dtype=[("mesh", "<u4"), ("m", "<f4", 12), ("c", "<f4", 3), ("r", "<f4")], count=ninst, offset=o); o += ninst * 68
verts = np.frombuffer(buf, dtype=[("xyz", "<f4", 3), ("n", "<f4", 3), ("st", "<f4", 2)], count=nvert, offset=o); o += nvert * 32
indexes = np.frombuffer(buf, dtype="<u4", count=nidx, offset=o)

# ---- bounds of the shadowed region (engine units)
if "--bounds" in sys.argv:
    i = sys.argv.index("--bounds"); bb = np.array([float(x) for x in sys.argv[i + 1:i + 7]]).reshape(2, 3)
elif "bounds_units" in cfg:
    bb = np.array(cfg["bounds_units"], np.float64)
else:
    raise SystemExit("no bounds: pass --bounds or set shadow.bounds_units in naboo_config.json")
corners = np.array([[bb[i][0], bb[j][1], bb[k][2]] for i in (0, 1) for j in (0, 1) for k in (0, 1)])

# ---- sun space: U horizontal, V up the slope, depth grows away from the sun
U = np.cross([0.0, 0.0, 1.0], sun); U /= np.linalg.norm(U)
V = np.cross(sun, U)
cu, cv, cs = corners @ U, corners @ V, corners @ sun
scale = SIZE / max(cu.max() - cu.min(), cv.max() - cv.min())          # texels per unit
W = int(np.ceil((cu.max() - cu.min()) * scale / 4) * 4); H = int(np.ceil((cv.max() - cv.min()) * scale / 4) * 4)
W = min(W, SIZE); H = min(H, SIZE)
u0, v0 = cu.min(), cv.min()
d_near = cs.max() + 64.0; d_range = (cs.max() - cs.min()) + 128.0
rowU = np.array([U[0] * scale, U[1] * scale, U[2] * scale, -u0 * scale])
rowV = np.array([V[0] * scale, V[1] * scale, V[2] * scale, -v0 * scale])
rowD = np.array([-sun[0] / d_range, -sun[1] / d_range, -sun[2] / d_range, d_near / d_range])
print("map %d x %d, %.2f units per texel, depth range %.0f units (%.2f units per step)" % (W, H, 1 / scale, d_range, d_range / 65535))
DETAIL = None
if "--detail" in sys.argv:
    # The finer map covers every place a player can stand, with a margin (the box and the heights of what receives
    # the shadows there: detail_box_units, detail_z_range_units). detail_scale may be a fraction: the map may not be
    # wider than 16384 texels.
    x0, y0, x1, y1 = [float(v) for v in cfg["detail_box_units"]]; K = float(cfg.get("detail_scale", 3))
    zr = cfg.get("detail_z_range_units", [bb[0][2], bb[1][2]])
    c2 = np.array([[x, y, z, 1.0] for x in (x0, x1) for y in (y0, y1) for z in (float(zr[0]), float(zr[1]))])
    du = c2 @ rowU; dv = c2 @ rowV
    du0 = max(0, int(np.floor(du.min()))); dv0 = max(0, int(np.floor(dv.min())))
    du1 = min(W, int(np.ceil(du.max()))); dv1 = min(H, int(np.ceil(dv.max())))
    DETAIL = (du0, dv0, K)
    rowU = rowU * K; rowU[3] -= du0 * K
    rowV = rowV * K; rowV[3] -= dv0 * K
    W = int(round((du1 - du0) * K)); H = int(round((dv1 - dv0) * K)); scale *= K
    # the main map leaves out placements smaller than min_caster_radius_units (their shadows would be single blurred
    # texels); here balustrade pieces, benches, lamp posts and pots are exactly what the finer texels are for
    MIN_R = float(cfg.get("detail_min_caster_radius_units", 16.0))
    assert W <= 16384 and H <= 16384, (W, H)
    print("detail map %d x %d over main texels %d..%d x %d..%d, %.2f units per texel" % (W, H, du0, du1, dv0, dv1, 1 / scale))

# ---- materials: who casts, and cutout alpha
script = ""
for f in glob.glob(os.path.join(game, "shaders", "*.shader")):
    script += open(f, encoding="latin1").read() + "\n"
blocks = {}
for m in re.finditer(r"^(\S+)\s*\n\{(.*?)^\}", script, re.S | re.M):
    blocks[m.group(1).lower()] = m.group(2)
alpha_maps = {}


def alpha_of(shader):
    """None for an opaque caster, or (h, w, bool array) for a cutout material."""
    body = blocks.get(shader.lower())
    if body is None or "alphafunc" not in body.lower():
        return None
    mm = re.search(r"^\s*map\s+(\S+)", body, re.M | re.I)
    if not mm:
        return None
    tex = mm.group(1)
    if tex in alpha_maps:
        return alpha_maps[tex]
    res = None
    for ext in (".png", ".tga", ".jpg"):
        p = os.path.join(game, os.path.splitext(tex)[0] + ext)
        if os.path.exists(p):
            from PIL import Image
            im = Image.open(p)
            if im.mode in ("RGBA", "LA"):
                a = im.getchannel("A")
                if max(a.size) > 1024:
                    a = a.resize((max(1, a.size[0] * 1024 // max(a.size)), max(1, a.size[1] * 1024 // max(a.size))), Image.BILINEAR)
                # a leaf is there where the source cuts it: the game's 0.5 over the gain its texture was converted with
                _g = _CFG_ALL.get("foliage_alpha_gain_overrides", {}); _gl = {k.lower(): float(v) for k, v in _g.items()}
                res = np.asarray(a) >= 127.5 / _gl.get(os.path.splitext(os.path.basename(p))[0].lower(), float(_CFG_ALL.get("foliage_alpha_gain", 1.6)))
            break
    alpha_maps[tex] = res
    return res


casts = np.zeros(nmat, bool); cut = [None] * nmat
for i in range(nmat):
    fl = int(mats["flags"][i]); name = mats["shader"][i].split(b"\0")[0].decode("latin1")
    if (fl & 1) or ((fl >> 1) & 7) == 1 or ((fl >> 8) & 255):       # blended, water, or partly transparent
        continue
    casts[i] = True; cut[i] = alpha_of(name)
print("materials %d, casting %d, of those cutout with an alpha map %d" % (nmat, casts.sum(), sum(c is not None for c in cut)))

# ---- splat
depth = np.full(H * W, np.float32(2.0))
BUCKETS = [1, 2, 3, 4, 6, 8, 12, 16, 24, 32, 48, 64, 96, 128, 192, 256, 384, 512, 768, 1024, 1536, 2048, 4096, 8192, 16384]
lattice = {}


def lat(n):
    if n not in lattice:
        i, j = np.meshgrid(np.arange(n + 1), np.arange(n + 1), indexing="ij")
        k = (i + j) <= n
        a_, b_ = i[k] / n, j[k] / n
        if n == 1:                                           # corners and centre
            a_ = np.append(a_, 1 / 3); b_ = np.append(b_, 1 / 3)
        lattice[n] = np.stack([1 - a_ - b_, a_, b_], 1).astype(np.float32)
    return lattice[n]


n_samples = 0; n_tris = 0; n_cut = 0


def splat(P3, UV, amap):
    """P3 (T,3,3) sun-space corners (u texels, v texels, depth 0..1); UV (T,3,2) or None."""
    global n_samples, n_tris, n_cut
    mn = P3[:, :, :2].min(1); mx = P3[:, :, :2].max(1)
    k = (mx[:, 0] >= 0) & (mx[:, 1] >= 0) & (mn[:, 0] < W) & (mn[:, 1] < H)
    if not k.any():
        return
    P3 = P3[k]; UV = UV[k] if UV is not None else None
    e = np.stack([P3[:, 1, :2] - P3[:, 0, :2], P3[:, 2, :2] - P3[:, 1, :2], P3[:, 0, :2] - P3[:, 2, :2]], 1)
    L = np.sqrt((e ** 2).sum(2)).max(1)
    need = np.maximum(np.ceil(L / STEP), 1)
    bi = np.searchsorted(BUCKETS, need)
    n_tris += len(P3)
    for b in np.unique(bi):
        sel = np.flatnonzero(bi == b)
        B = lat(BUCKETS[min(b, len(BUCKETS) - 1)])
        per = max(1, 3000000 // len(B))
        for s0 in range(0, len(sel), per):
            ss = sel[s0:s0 + per]
            S = np.einsum("kc,tcx->tkx", B, P3[ss]).reshape(-1, 3)
            keep = None
            if amap is not None:
                T = np.einsum("kc,tcx->tkx", B, UV[ss]).reshape(-1, 2)
                ah, aw = amap.shape
                tx = np.floor((T[:, 0] % 1.0) * aw).astype(np.int64) % aw; ty = np.floor((T[:, 1] % 1.0) * ah).astype(np.int64) % ah
                keep = amap[ty, tx]
                n_cut += int((~keep).sum())
            x = np.floor(S[:, 0]).astype(np.int64); y = np.floor(S[:, 1]).astype(np.int64)
            ok = (x >= 0) & (x < W) & (y >= 0) & (y < H)
            if keep is not None:
                ok &= keep
            idx = y[ok] * W + x[ok]
            np.minimum.at(depth, idx, S[ok, 2])
            n_samples += int(ok.sum())


R4 = np.stack([rowU, rowV, rowD]).astype(np.float64)        # (3,4)
n_small = 0
last = time.time()
RASTER = os.path.join(HERE, "bin", "shadow_raster.exe")
use_raster = os.path.exists(RASTER) and "--lattice" not in sys.argv
if use_raster:
    import subprocess, tempfile
    SUB = int(cfg.get("raster_sub", 3)); RANK = int(cfg.get("raster_rank", 4))
    tmp = tempfile.mkdtemp(prefix="shadow_raster_", dir=OUTDIR)
    jobp = os.path.join(tmp, "job.bin"); rawp = os.path.join(tmp, "depth.raw")
    with open(jobp, "wb") as f:
        f.write(struct.pack("<4s5i", b"SJOB", W, H, SUB, RANK, nmat))
        f.write(R4.astype("<f8").tobytes()); f.write(struct.pack("<d", MIN_R))
        for i in range(nmat):
            am = cut[i]
            if am is None:
                f.write(struct.pack("<3i", int(casts[i]), 0, 0))
            else:
                f.write(struct.pack("<3i", int(casts[i]), am.shape[1], am.shape[0])); f.write(np.ascontiguousarray(am, np.uint8).tobytes())
    del buf
    # the finer map also keeps how much of an edge texel its caster covers (see shadow_raster.cpp, "layers")
    LAYERS = bool(DETAIL) and int(cfg.get("detail_cover", 1)) != 0
    CARDS = sys.argv[sys.argv.index("--cards") + 1] if "--cards" in sys.argv else None
    r = subprocess.run([RASTER, TWORLD, jobp, rawp] + (["layers"] if LAYERS else []) + (["cards=" + CARDS] if CARDS else []), capture_output=True, text=True)
    print(r.stdout.strip(), flush=True)
    if r.returncode != 0:
        raise SystemExit("shadow_raster failed: " + r.stderr[-400:])
    for line in r.stdout.splitlines():
        mm = re.search(r"too small (\d+), triangles (\d+), sub-cells written (\d+) M", line)
        if mm:
            n_small = int(mm.group(1)); n_tris = int(mm.group(2)); n_samples = int(mm.group(3)) * 1000000
    q = np.fromfile(rawp, "<u2")
    cover = None
    if LAYERS:
        assert len(q) == W * H * 2, (len(q), W, H)
        cover = q[1::2].copy(); q = q[0::2].copy()
    assert len(q) == W * H, (len(q), W, H)
    depth = np.where(q == 65535, np.float32(2.0), q.astype(np.float32) / np.float32(65535.0))
    del q
    os.remove(jobp); os.remove(rawp); os.rmdir(tmp)
for ii in range(0 if use_raster else ninst):
    inst = insts[ii]; me = meshes[inst["mesh"]]
    M = inst["m"].reshape(3, 4).astype(np.float64)
    # placement sphere against the map rectangle
    c4 = np.append(inst["c"].astype(np.float64), 1.0); cu_, cv_ = R4[0] @ c4, R4[1] @ c4; rr = float(inst["r"]) * scale
    if cu_ + rr < 0 or cv_ + rr < 0 or cu_ - rr > W or cv_ - rr > H:
        continue
    if float(inst["r"]) < MIN_R:
        n_small += 1; continue
    T34 = R4[:, :3] @ M[:, :3]; T4 = R4[:, :3] @ M[:, 3] + R4[:, 3]
    vx = verts["xyz"][me["fv"]:me["fv"] + me["nv"]].astype(np.float64)
    sv = (vx @ T34.T + T4).astype(np.float32)               # all mesh corners in sun space
    for s in range(int(me["lfs"][0]), int(me["lfs"][0]) + int(me["lns"][0])):
        sb = subs[s]
        if not casts[sb["mat"]] or sb["ni"] == 0:
            continue
        ix = indexes[me["fi"] + sb["fi"]:me["fi"] + sb["fi"] + sb["ni"]].reshape(-1, 3).astype(np.int64)
        am = cut[sb["mat"]]
        uv = verts["st"][me["fv"]:me["fv"] + me["nv"]][ix] if am is not None else None
        splat(sv[ix], uv, am)
    if time.time() - last > 30:
        last = time.time(); print("  placement %d of %d, %d M samples, %.0f s" % (ii, ninst, n_samples // 1000000, time.time() - t0), flush=True)
depth = depth.reshape(H, W)
print("triangles %d, samples %d M (cut away by alpha %d M)   %.0f s" % (n_tris, n_samples // 1000000, n_cut // 1000000, time.time() - t0))

# ---- close isolated pinholes: a texel deeper than all eight neighbours takes the deepest neighbour
pad = np.pad(depth, 1, mode="edge")
nb_max = np.full_like(depth, -1.0)
for dy in (0, 1, 2):
    for dx in (0, 1, 2):
        if dy == 1 and dx == 1:
            continue
        np.maximum(nb_max, pad[dy:dy + H, dx:dx + W], out=nb_max)
hole = depth > nb_max + (2.0 / 65535)
depth[hole] = nb_max[hole]
if use_raster and cover is not None:
    cover = cover.reshape(H, W); cover[hole] = 65535
del pad, nb_max
covered = depth <= 1.0
print("texels covered %.1f %%, pinholes closed %d" % (100.0 * covered.mean(), int(hole.sum())))
d16 = np.where(covered, np.clip(np.round(depth * 65535.0), 0, 65534), 65535).astype("<u2")

# ---- write DDS (DX10 header, DXGI_FORMAT_R16_UNORM = 56)
DDSD = 0x1 | 0x2 | 0x4 | 0x1000 | 0x8                        # caps, height, width, pixelformat, pitch
hdr = struct.pack("<4sIIIIIII", b"DDS ", 124, DDSD, H, W, W * 2, 0, 1) + b"\0" * 44
hdr += struct.pack("<II4sIIIII", 32, 0x4, b"DX10", 0, 0, 0, 0, 0)       # pixel format: FOURCC DX10
hdr += struct.pack("<IIIII", 0x1000, 0, 0, 0, 0)                        # caps: texture
hdr += struct.pack("<IIIII", 56, 3, 0, 1, 0)                            # R16_UNORM, 2D, no misc, array 1
assert len(hdr) == 148
out_dds = os.path.join(OUTDIR, mapname + ("_shadow2.dds" if DETAIL else "_shadow.dds"))
if use_raster and cover is not None:                                    # depth and cover: R16G16_UNORM = 35
    hdr = hdr[:20] + struct.pack("<I", W * 4) + hdr[24:128] + struct.pack("<IIIII", 35, 3, 0, 1, 0)
    with open(out_dds, "wb") as f:
        f.write(hdr)
        for y0_ in range(0, H, 512):
            f.write(np.stack([d16[y0_:y0_ + 512], cover[y0_:y0_ + 512]], -1).astype("<u2").tobytes())
    print("texels with a caster's edge over something farther: %.2f %%" % (100.0 * float((cover < 65535).mean())))
else:
    with open(out_dds, "wb") as f:
        f.write(hdr); f.write(d16.tobytes())

# ---- sidecar with the transform and a reduced copy (deepest value of each block: errs towards "lit")
fy = max(1, H // LOW); fx = max(1, W // LOW)
lh, lw = H // fy, W // fx
low = d16[:lh * fy, :lw * fx].reshape(lh, fy, lw, fx).max(axis=(1, 3))
out_side = os.path.join(OUTDIR, mapname + (".tshadow2" if DETAIL else ".tshadow"))
if DETAIL:
    with open(out_side, "wb") as f:
        f.write(struct.pack("<4sIII", b"TSH2", 1, W, H))
        f.write(struct.pack("<4f", float(DETAIL[0]), float(DETAIL[1]), float(DETAIL[2]), 0.0))
with open(out_side if not DETAIL else os.devnull, "wb") as f:
    f.write(struct.pack("<4sIIIII", b"TSHD", 1, W, H, lw, lh))
    f.write(struct.pack("<12f", *rowU, *rowV, *rowD))
    f.write(struct.pack("<4f", 1.0 / scale, d_range, float(fx), float(fy)))
    f.write(low.astype("<u2").tobytes())
rep = {"seconds": round(time.time() - t0, 1), "width": W, "height": H, "units_per_texel": round(1 / scale, 3), "depth_range_units": round(d_range, 1),
       "triangles": int(n_tris), "samples_millions": n_samples // 1000000, "covered_percent": round(100.0 * float(covered.mean()), 1),
       "pinholes_closed": int(hole.sum()), "small_placements_skipped": int(n_small), "dds_bytes": os.path.getsize(out_dds), "cpu_copy": [int(lw), int(lh)]}
print(json.dumps(rep, indent=1))
