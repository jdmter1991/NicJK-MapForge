"""Baked lighting for a WoW map exported to NicJK's cooked world (tworld): sun shadow map, vertex AO and vertex GI with
DevoGI's light transport (DevoJK by Devoted, GPLv2: bin/bake_devogi_tworld.exe, src/bake_devogi_tworld.cpp), all from
the map's own data. No Blender, no source scene: the light is WoW's (the .tworld header that wow.export's
JATWorldBuilder.read_light / write_tworld wrote) and the surface colours are the map's own textures.

  py wow_bake.py <game_dir (the folder with maps/ shaders/ textures/)> <mapname> <out_dir> [--steps shadow,ao,devogi,plain]
                 [--rays 128] [--shadow-size 8192] [--detail] [--ao-reach 128] [--ao-rays 32]

Writes into <out_dir> (never into <game_dir>):
  shadow/  <map>_shadow.dds + <map>.tshadow (+ _shadow2.dds / .tshadow2 with --detail)    bake_sun_shadow.py
  ao/      <map>.tao                                                                         bin/bake_vertex_ao.exe
  devogi/  <map>.tgi + <map>.tgix + <map>_gi.dds  (DevoGI transport, 8 bounces)              bin/bake_devogi_tworld.exe
  plain/   the same files from the older transport (2 bounces + gains), for comparison       bin/bake_vertex_gi.exe
  work/    <map>.tworld (bake copy: non-casting materials marked blended), gi_inputs.txt(.maps), timings.json
Install = copy the files of the wanted folders next to maps/<map>.tworld; the renderer finds them by the map's name.

GI inputs (the WoW counterpart of tools/naboo/pipeline/bake_gi_inputs.py):
  sun   the header's sun direction; its strength and the sky's are chosen so that the renderer's source-light path
        (linear light, AgX tone curve, tworld.frag) shows an open, upward-facing surface of the map's mean colour as
        bright as WoW's own shading does (wow.export viewport, mpv_light.inc.glsl: texture * (ambient + direct * N.L)),
        once in shade and once in full sun. Colours: WoW's direct and ambient colours, in linear light.
  sky   a sky map of that radiance with the ambient's colour over the upper half; the lower half at 0.6 of it (WoW's
        horizon / ground ambient: walls keep most of it, the void below a floating map is not black).
  m     per material: the mean colour of its texture (the shader's 'map' image) in linear light, the opaque share
        of cut-out (alphaFunc) textures, and whether it blocks light (glows, auras, clouds, orbs and other effect cards
        do not). Plus <inputs>.maps: colour and solid share by place for every material (96 x 96).
"""
import sys, os, re, json, time, struct, shutil, subprocess, glob, math
import numpy as np
from PIL import Image
Image.MAX_IMAGE_PIXELS = None

HERE = os.path.dirname(os.path.abspath(__file__))
BIN = os.path.join(HERE, "bin")
PY = sys.executable


def arg(name, default):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default


game, mapname, out = sys.argv[1], sys.argv[2], sys.argv[3]
STEPS = arg("--steps", "shadow,ao,devogi,plain").split(",")
RAYS = int(arg("--rays", "128"))
CFG = json.load(open(os.environ.get("DEVOGI_CONFIG", os.path.join(HERE, "devogi_config.json")), encoding="utf-8"))
NOCAST = [s.lower() for s in CFG.get("no_cast_substrings", [])]
work = os.path.join(out, "work"); os.makedirs(work, exist_ok=True)
tw_path = os.path.join(game, "maps", mapname + ".tworld")
timings = json.load(open(os.path.join(work, "timings.json"))) if os.path.exists(os.path.join(work, "timings.json")) else {}

# ---- the world file (docs/WORLD_FORMAT.md, version 2)
raw = bytearray(open(tw_path, "rb").read())
HDR = "<4sIIIIIII6ff9f2I2f"
h = struct.unpack_from(HDR, raw, 0)
assert h[0] == b"TWLD" and h[1] == 2
nmat, nmesh, nsub, ninst, nvert, nidx = h[2:8]
sun_dir = np.array(h[15:18], np.float64); sun_dir /= np.linalg.norm(sun_dir)
sun_col = np.array(h[18:21], np.float64); amb_col = np.array(h[21:24], np.float64)
o = 112
MAT = np.dtype([("shader", "S64"), ("tint", "<f4", 3), ("flags", "<u4")])
MESH = np.dtype([("fv", "<u4"), ("nv", "<u4"), ("fi", "<u4"), ("ni", "<u4"), ("nl", "<u4"), ("lf", "<u4", 3), ("ln", "<u4", 3), ("c", "<f4", 3), ("r", "<f4")])
SUB = np.dtype([("mat", "<u4"), ("first", "<u4"), ("num", "<u4"), ("pad", "<u4")])
INST = np.dtype([("mesh", "<u4"), ("m", "<f4", 12), ("c", "<f4", 3), ("r", "<f4")])
VERT = np.dtype([("xyz", "<f4", 3), ("n", "<f4", 3), ("st", "<f4", 2)])
b = bytes(raw)
mats = np.frombuffer(b, MAT, nmat, o).copy(); mat_off = o; o += nmat * 80
meshes = np.frombuffer(b, MESH, nmesh, o); o += nmesh * 60
subs = np.frombuffer(b, SUB, nsub, o); o += nsub * 16
insts = np.frombuffer(b, INST, ninst, o); o += ninst * 68
verts = np.frombuffer(b, VERT, nvert, o); o += nvert * 32
index = np.frombuffer(b, "<u4", nidx, o)
shaders = [m["shader"].split(b"\0")[0].decode("latin1") for m in mats]

# ---- shader scripts: each material's image and whether it is a cut-out or blended
script = ""
for f in glob.glob(os.path.join(game, "shaders", "*.shader")):
    script += open(f, encoding="latin1").read() + "\n"
blocks = {m.group(1).lower(): m.group(2) for m in re.finditer(r"^(\S+)\s*\n\{(.*?)^\}", script, re.S | re.M)}
info = []
for i, sh in enumerate(shaders):
    body = blocks.get(sh.lower(), "")
    mm = re.search(r"^\s*map\s+(\S+)", body, re.M | re.I)
    tex = mm.group(1) if mm else sh
    img = None
    for ext in (".png", ".tga", ".jpg"):
        p = os.path.join(game, os.path.splitext(tex)[0] + ext)
        if os.path.exists(p):
            img = p; break
    blended = bool(re.search(r"blendFunc", body, re.I)) or bool(int(mats["flags"][i]) & 1)
    cutout = bool(re.search(r"alphaFunc", body, re.I))
    fx = any(s in os.path.basename(tex).lower() for s in NOCAST)
    info.append({"shader": sh, "image": img, "blended": blended, "cutout": cutout, "casts": not (blended or fx)})

# ---- bake copy of the world file: materials that must not block light are marked blended (flag 1), which every
# baker (shadow raster, AO, GI) already skips. The game keeps reading the original file.
bake_tw = os.path.join(work, mapname + ".tworld")
for i, it in enumerate(info):
    if not it["casts"]:
        struct.pack_into("<I", raw, mat_off + i * 80 + 76, int(mats["flags"][i]) | 1)
open(bake_tw, "wb").write(raw)
print("materials %d, blocking light %d (not: %s)" % (nmat, sum(it["casts"] for it in info),
      ", ".join(os.path.basename(it["shader"]) for it in info if not it["casts"]) or "-"))

# ---- placed geometry: bounds of what casts, area per material (for the map's mean colour)
lo = np.full(3, 1e30); hi = -lo; area = np.zeros(nmat)
for ii in range(ninst):
    me = meshes[insts[ii]["mesh"]]; M = insts[ii]["m"].astype(np.float64).reshape(3, 4)
    v = verts["xyz"][me["fv"]:me["fv"] + me["nv"]].astype(np.float64) @ M[:, :3].T + M[:, 3]
    for s in subs[me["lf"][0]:me["lf"][0] + me["ln"][0]]:
        ix = index[me["fi"] + s["first"]:me["fi"] + s["first"] + s["num"]].reshape(-1, 3).astype(np.int64)
        if len(ix) == 0:
            continue
        a = 0.5 * np.linalg.norm(np.cross(v[ix[:, 1]] - v[ix[:, 0]], v[ix[:, 2]] - v[ix[:, 0]]), axis=1).sum()
        area[s["mat"]] += a
        if info[s["mat"]]["casts"]:
            used = v[np.unique(ix)]; lo = np.minimum(lo, used.min(0)); hi = np.maximum(hi, used.max(0))


def run(label, cmd, env=None):
    print("== %s: %s" % (label, " ".join('"%s"' % c if " " in c else c for c in cmd)), flush=True)
    t = time.time()
    r = subprocess.run(cmd, env=env, capture_output=True, text=True)
    sec = round(time.time() - t, 1)
    log = os.path.join(work, label + ".log")
    open(log, "w").write(r.stdout + "\n" + r.stderr)
    print("\n".join(r.stdout.strip().splitlines()[-6:]))
    if r.returncode != 0:
        raise SystemExit("%s failed (%d), see %s:\n%s" % (label, r.returncode, log, r.stderr[-800:]))
    timings[label] = sec
    print("   %s: %.1f s" % (label, sec), flush=True)
    json.dump(timings, open(os.path.join(work, "timings.json"), "w"), indent=1)


# ---- 1. sun shadow map
if "shadow" in STEPS:
    d = os.path.join(out, "shadow"); os.makedirs(d, exist_ok=True)
    mg = 64.0
    bb = [lo[0] - mg, lo[1] - mg, lo[2] - mg, hi[0] + mg, hi[1] + mg, hi[2] + mg]
    cmd = [PY, os.path.join(HERE, "bake_sun_shadow.py"), game, mapname, "--tworld", bake_tw, "--out", d,
           "--size", arg("--shadow-size", "8192"), "--bounds"] + ["%.1f" % v for v in bb]
    run("shadow", cmd)
    if "--detail" in sys.argv:
        run("shadow2", cmd + ["--detail"])

# ---- 2. ambient occlusion per vertex (each mesh's own)
if "ao" in STEPS:
    d = os.path.join(out, "ao"); os.makedirs(d, exist_ok=True)
    run("ao", [os.path.join(BIN, "bake_vertex_ao.exe"), bake_tw, os.path.join(d, mapname + ".tao"), arg("--ao-reach", "128"), arg("--ao-rays", "32")])


# ---- 3. GI inputs from WoW's light and the textures
def srgb_dec(c):
    c = np.asarray(c, np.float64)
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


# tworld.frag agx(): inset, a degree-8 curve over log2, outset (GLSL mat3 constructors are column-major)
_IN = np.array([0.701989, 0.083298, 0.067865, 0.198952, 0.808587, 0.139768, 0.077342, 0.095611, 0.770925]).reshape(3, 3).T
_OUT = np.array([1.398845, -0.073589, -0.096968, -0.225354, 1.084129, -0.160073, -0.136791, 0.000204, 1.281611]).reshape(3, 3).T
_P = [-257.069643, 1028.28066, -1644.30613, 1341.89753, -597.783529, 147.009299, -17.8990166, 0.879824114, -0.0101581229]


def agx(c):
    v = np.maximum(_IN @ np.asarray(c, np.float64), 1e-10)
    t = np.clip((np.log2(v) + 12.5) / 16.6, 0, 1)
    p = np.zeros(3)
    for k in _P:
        p = p * t + k
    p = np.clip(p, 0, 1)
    return np.maximum(_OUT @ p ** 2.2, 0) ** (1 / 2.2)


def solve(alb_lin, base_light, target):
    """light L (3) with agx(alb_lin * (base_light + L)) = target, channel by channel (a few sweeps: agx mixes them)"""
    L = np.full(3, 0.5)
    for _ in range(8):
        for c in range(3):
            lo_, hi_ = 0.0, 64.0
            for _ in range(60):
                mid = 0.5 * (lo_ + hi_); x = L.copy(); x[c] = mid
                if agx(alb_lin * (base_light + x))[c] < target[c]:
                    lo_ = mid
                else:
                    hi_ = mid
            L[c] = 0.5 * (lo_ + hi_)
    return L


if "devogi" in STEPS or "plain" in STEPS:
    t = time.time()
    MAPN = 96
    lines_m = []; maps = []; means = np.zeros((nmat, 3)); cache = {}
    for i, it in enumerate(info):
        p = it["image"]; tint = mats["tint"][i].astype(np.float64)
        if p is None:
            rgb = np.array([0.35, 0.35, 0.35]); cov = 1.0; disp = np.array([0.6, 0.6, 0.6])
        else:
            if p not in cache:
                full = Image.open(p).convert("RGBA")
                small = np.asarray(full.resize((64, 64), Image.BOX)).astype(np.float64) / 255.0
                solid = np.asarray(full.getchannel("A").resize((min(full.width, 512), min(full.height, 512)), Image.NEAREST)) >= 128
                amap = np.asarray(Image.fromarray(((np.asarray(full.getchannel("A")) >= 128) * 255).astype(np.uint8)).resize((MAPN, MAPN), Image.BOX))
                cmap = np.asarray(full.resize((MAPN, MAPN), Image.BOX)).astype(np.float64) / 255.0
                cache[p] = (small, float(solid.mean()), amap, cmap)
            small, solid_share, amap, cmap = cache[p]
            w = (small[..., 3] >= 0.5) if it["cutout"] else np.ones(small.shape[:2], bool)
            c = small[..., :3][w] if w.any() else small[..., :3].reshape(-1, 3)
            c = np.clip(c * tint, 0, 1)
            disp = c.mean(0); rgb = srgb_dec(c).mean(0)
            cov = solid_share if it["cutout"] else 1.0
            q = srgb_dec(np.clip(cmap[..., :3] * tint, 0, 1))
            if it["cutout"]:
                q = np.where(cmap[..., 3:4] >= 0.25, q, rgb)
                maps.append((i, 0, np.ascontiguousarray(amap, np.uint8).tobytes()))
            maps.append((i, 1, np.ascontiguousarray(q, "<f4").tobytes()))
        means[i] = disp
        lines_m.append("m %.5f %.5f %.5f %.4f %d" % (rgb[0], rgb[1], rgb[2], cov, 1 if it["casts"] else 0))
    # the map's mean surface colour (display values), by area of what blocks light
    wts = np.array([area[i] if info[i]["casts"] else 0.0 for i in range(nmat)])
    mean_disp = (means * wts[:, None]).sum(0) / max(wts.sum(), 1e-9)
    alb = srgb_dec(mean_disp)
    # WoW's shading of an open upward surface (wow.export viewport): texture * (ambient + direct * N.L)
    ndl = max(float(sun_dir[2]), 0.05)
    if CFG.get("gi_target", "classic") == "wow_viewport":
        t_shade = np.clip(mean_disp * amb_col, 0, 1); t_sun = np.clip(mean_disp * (amb_col + sun_col * ndl), 0, 1)
    else:
        # the renderer's own lighting of these maps without a bake (tworld.frag, physically based path, rough
        # non-metal, N up): texture * ( ambient * 1.7 * hemi + sun * 1.2 * N.L ), hemi = 1.15 * ( 0.92 + 0.08 N.L )
        ambF = amb_col * 1.7 * 1.15 * (0.92 + 0.08 * ndl)
        t_shade = np.clip(mean_disp * ambF, 0, 1); t_sun = np.clip(mean_disp * (ambF + sun_col * 1.2 * ndl), 0, 1)
    t_shade = np.minimum(t_shade, 0.97); t_sun = np.minimum(t_sun, 0.97)          # AgX never quite reaches white
    gain = float(CFG.get("gi_light_gain", 1.0))
    # Brightness only: solved on a grey surface of the mean colour's luminance (solving each channel would make the
    # sun orange, to undo AgX's desaturation of the yellow stone); the colours stay WoW's, in linear light.
    LUM = np.array([0.2126, 0.7152, 0.0722])
    grey = lambda v: np.full(3, float(LUM @ v))
    hue = lambda c: srgb_dec(np.clip(c, 0, 1)) / max(float(LUM @ srgb_dec(np.clip(c, 0, 1))), 1e-6)
    alb_g = grey(alb); hs = hue(amb_col); hz = hue(sun_col)
    s_lum = solve(alb_g, np.zeros(3), grey(t_shade))[1]
    sky_L = s_lum * hs * gain
    z_lum = solve(alb_g, np.full(3, s_lum), grey(t_sun))[1]
    sunE = z_lum * hz * gain / ndl                         # sunE * N.L is the sun's light on the upward surface
    lower = float(CFG.get("sky_lower_share", 0.6))
    SW, SH = 64, 32
    sky = np.zeros((SH, SW, 3))
    for y in range(SH):
        el = (y + 0.5) / SH * 180.0 - 90.0
        sky[y, :, :] = sky_L * (1.0 if el >= 0 else lower)
    lines = ["sun %.6f %.6f %.6f %.6f %.6f %.6f" % (*sun_dir, *sunE),
             "sky " + " ".join(["0"] * 27),
             "bouncegain %.3f" % float(CFG.get("plain_bounce_gain", 1.10)),
             "bouncegain2 %.3f" % float(CFG.get("plain_bounce_gain2", 1.80)),
             "skymap %d %d " % (SW, SH) + " ".join("%.5f" % v for v in sky.reshape(-1))] + lines_m
    inp = os.path.join(work, "gi_inputs.txt")
    open(inp, "w").write("\n".join(lines) + "\n")
    with open(inp + ".maps", "wb") as f:
        f.write(struct.pack("<4sII", b"GIMP", 1, len(maps)))
        for i, kind, data in maps:
            f.write(struct.pack("<4i", i, kind, MAPN, MAPN)); f.write(data)
    calib = {"sun_dir": [round(float(v), 4) for v in sun_dir], "wow_direct": sun_col.round(3).tolist(), "wow_ambient": amb_col.round(3).tolist(),
             "mean_surface_display": mean_disp.round(3).tolist(), "sky_radiance": sky_L.round(4).tolist(), "sun_E": sunE.round(4).tolist(),
             "check_shade": agx(alb * sky_L).round(3).tolist(), "target_shade": t_shade.round(3).tolist(),
             "check_sun": agx(alb * (sky_L + sunE * ndl)).round(3).tolist(), "target_sun": t_sun.round(3).tolist()}
    json.dump(calib, open(os.path.join(work, "gi_calibration.json"), "w"), indent=1)
    print("GI inputs:", json.dumps(calib))
    timings["gi_inputs"] = round(time.time() - t, 1)


def gi(label, exe, env=None):
    d = os.path.join(out, label); os.makedirs(d, exist_ok=True)
    tgi = os.path.join(work, mapname + "_" + label + ".tgi")
    run(label, [os.path.join(BIN, exe), bake_tw, os.path.join(work, "gi_inputs.txt"), tgi, str(RAYS)], env)
    # Placements made only of materials that block no light (effect cards: glows, auras, clouds, orbs) have no
    # receiving surface for the baker, which writes them as baked with no light (0, 0, 0, 255): in the game they
    # came out black. They get the mean value of the baked placements instead (the scene's average sky + bounce).
    g = bytearray(open(tgi, "rb").read())
    ib = 28 + nvert * 4
    P = np.frombuffer(bytes(g[ib:ib + ninst * 4]), np.uint8).reshape(-1, 4).copy()
    fxmesh = set()
    for mi in range(nmesh):
        ms = subs[meshes[mi]["lf"][0]:meshes[mi]["lf"][0] + meshes[mi]["ln"][0]]["mat"]
        if len(ms) and not any(info[int(m)]["casts"] for m in ms):
            fxmesh.add(mi)
    fx = np.array([int(insts[i]["mesh"]) in fxmesh for i in range(ninst)])
    ok = ~fx & (P[:, 3] > 0) & (P[:, :3].sum(1) > 0)
    if fx.any() and ok.any():
        e = np.sqrt((((P[ok, :3].astype(np.float64) / 255.0) ** 2) * 2.0).mean(0) / 2.0) * 255.0   # mean in light, re-encoded
        P[fx, :3] = np.round(e).astype(np.uint8); P[fx, 3] = 255
        g[ib:ib + ninst * 4] = P.tobytes()
        open(tgi, "wb").write(bytes(g))
        print("effect-card placements given the mean baked light %s: %d" % (np.round(e).astype(int).tolist(), int(fx.sum())))
    shutil.copyfile(tgi, os.path.join(d, mapname + ".tgi"))
    if os.path.exists(tgi + "x"):
        r = subprocess.run([PY, os.path.join(HERE, "pack_gix.py"), tgi + "x", d, mapname], capture_output=True, text=True)
        print(r.stdout.strip(), r.stderr.strip())


if "devogi" in STEPS:
    gi("devogi", "bake_devogi_tworld.exe", dict(os.environ, DEVOGI_LOOK=CFG.get("devogi_look", "devogi"), DEVOGI_BOUNCES=str(CFG.get("devogi_bounces", 8))))
if "plain" in STEPS:
    gi("plain", "bake_vertex_gi.exe")

json.dump(timings, open(os.path.join(work, "timings.json"), "w"), indent=1)
sizes = {os.path.relpath(p, out).replace("\\", "/"): os.path.getsize(p) for p in glob.glob(os.path.join(out, "*", mapname + "*")) if os.path.isfile(p) and not os.path.relpath(p, out).startswith("work")}
json.dump(sizes, open(os.path.join(work, "sizes.json"), "w"), indent=1)
print(json.dumps({"timings_s": timings, "bytes": sizes}, indent=1))
