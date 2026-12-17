"""Geometry preview of the Naboo ground repair: the source terrain next to the repaired terrain, seen from /here marks.
  py ground_preview.py <terrain_grid.npz> <naboo_config.json> <cams.json> <out_prefix> <mark> [<mark> ...]
Ground only (no objects, no lighting): flat grey shading by facing, repaired vertical faces in tan, the 1 m grid lines
drawn faintly so the shape reads. Camera as in cams.json (here_cams.py)."""
import sys, os, json, math
import numpy as np
from PIL import Image, ImageDraw

grid_p, cfg_p, cams_p, prefix = sys.argv[1:5]
marks = sys.argv[5:]
cfg = json.load(open(cfg_p, encoding="utf-8"))
sys.path.insert(0, os.path.dirname(os.path.abspath(cfg_p)))
import ground_repair as gr
UPM = float(cfg["units_per_metre"]); ORG = np.array(cfg["origin_m"], np.float64)
g = np.load(grid_p)["grid"].astype(np.float64)
grc = cfg.get("ground_repair", {})
_B = cfg["regions"][grc.get("region", "city")]["collision_bounds_m"]
_ed = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(grid_p))))       # <export>/dump/meshes/x.npz
OBJ = gr.object_tris(_ed, g, ORG, UPM)
g2, info, cliff, FIELD = gr.repair_all(g, grc, _B, OBJ, gr.prop_bases(os.path.join(_ed, "dump"), bounds=_B), gr.deck_ends(os.path.join(_ed, "dump"), g, bounds=_B))
_oc = OBJ.mean(1)
print(json.dumps(info))
cams = {c["name"]: c for c in json.load(open(cams_p))["cams"]}
W, H, R = 960, 540, 45


def patch(grid, c, r, cells=None):
    """triangles (n,3,3) and kinds (0 floor, 1 wall) of the grid cells within r m of c"""
    x0, y0 = grid[0, 0, 0], grid[0, 0, 1]
    i0 = max(int(c[0] - x0 - r), 0); i1 = min(int(c[0] - x0 + r), grid.shape[1] - 2)
    j0 = max(int(c[1] - y0 - r), 0); j1 = min(int(c[1] - y0 + r), grid.shape[0] - 2)
    jj, ii = np.mgrid[j0:j1 + 1, i0:i1 + 1]
    jj = jj.ravel(); ii = ii.ravel()
    keep = np.ones(len(jj), bool) if cells is None else ~cells[jj, ii]
    a = grid[jj, ii]; b = grid[jj, ii + 1]; d = grid[jj + 1, ii + 1]; cc = grid[jj + 1, ii]
    T = np.concatenate([np.stack([a, b, cc], 1)[keep], np.stack([b, d, cc], 1)[keep]])
    K = np.zeros(len(T), int)
    if cells is not None:
        sub = np.zeros_like(cells); sub[j0:j1 + 1, i0:i1 + 1] = cells[j0:j1 + 1, i0:i1 + 1]
        F, Wl = gr.cliff_mesh(grid, sub, FIELD)
        T = np.concatenate([T, F, Wl]); K = np.concatenate([K, np.zeros(len(F), int), np.ones(len(Wl), int)])
    # objects (their collision shapes) near the ground, kind 2
    sel = (np.abs(_oc[:, 0] - c[0]) < r) & (np.abs(_oc[:, 1] - c[1]) < r)
    O = OBJ[sel]
    gz = gr.bilinear(grid, O[:, :, 0].mean(1), O[:, :, 1].mean(1))
    O = O[(O[:, :, 2].min(1) < gz + 6.0) & (O[:, :, 2].max(1) > gz - 2.0)]
    T = np.concatenate([T, O]); K = np.concatenate([K, np.full(len(O), 2)])
    return T, K


def render(T, K, cam):
    eye = np.array(cam["pos"], np.float64) / UPM + ORG
    yaw = math.radians(cam["yaw"]); pd = math.radians(cam["pitch_down"])
    f = np.array([math.cos(pd) * math.cos(yaw), math.cos(pd) * math.sin(yaw), -math.sin(pd)])
    r = np.cross(f, [0, 0, 1.0]); r /= np.linalg.norm(r); u = np.cross(r, f)
    fx = W / 2 / math.tan(math.radians(cam.get("hfov", 106.26)) / 2)
    V = T - eye
    z = V @ f; x = V @ r; y = V @ u
    ok = (z > 0.3).all(1)
    T, K, z, x, y = T[ok], K[ok], z[ok], x[ok], y[ok]
    sx = W / 2 + fx * x / z; sy = H / 2 - fx * y / z
    n = np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0]); n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)
    lit = np.clip(n @ np.array([-0.45, 0.35, 0.82]), 0, 1) * 0.65 + 0.3
    order = np.argsort(-z.mean(1))
    im = Image.new("RGB", (W, H), (150, 190, 230)); dr = ImageDraw.Draw(im)
    for k in order:
        pts = list(zip(sx[k], sy[k]))
        if max(abs(p[0]) for p in pts) > 20000 or max(abs(p[1]) for p in pts) > 20000:
            continue
        v = lit[k]
        col = ((int(170 * v), int(170 * v), int(168 * v)), (int(205 * v), int(170 * v), int(120 * v)), (int(110 * v), int(140 * v), int(190 * v)))[K[k]]
        dr.polygon(pts, fill=col, outline=(int(col[0] * 0.85), int(col[1] * 0.85), int(col[2] * 0.85)))
    return im


outs = []
for m in marks:
    cam = cams[m]
    c = np.array(cam["pos"]) / UPM + ORG
    yaw = math.radians(cam["yaw"]); c = c + np.array([math.cos(yaw), math.sin(yaw), 0]) * (R * 0.6)
    a = render(*patch(g, c, R), cam); b = render(*patch(g2, c, R, cliff), cam)
    sheet = Image.new("RGB", (W * 2 + 8, H + 24), (20, 20, 20))
    sheet.paste(a, (0, 24)); sheet.paste(b, (W + 8, 24))
    d = ImageDraw.Draw(sheet)
    d.text((6, 6), "%s  source ground" % m, fill=(255, 255, 0)); d.text((W + 14, 6), "%s  repaired ground" % m, fill=(255, 255, 0))
    p = "%s_%s.jpg" % (prefix, m); sheet.save(p, quality=90); outs.append(p)
print("\n".join(outs))

