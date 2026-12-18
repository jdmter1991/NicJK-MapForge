"""Geometry check of the Naboo ground repair, step 1 of 2: writes the meshes Blender renders (ground_render_blend.py).
  py ground_render_prep.py <terrain_grid.npz> <repair.npz (z, cells, field)> <objects.npy|.pkl> <cams.json> <out.npz> [radius_m]
The repaired ground exactly as the cook builds it (grid triangles split like the cook's, step cells from cliff_mesh)
split into: ground the repair left alone, ground it raised or lowered, the step cells' vertical sides; plus the city's
object triangles (collision and backdrop walls). Only within radius_m (default 40) of the marks' cameras."""
import sys, os, json, pickle
import numpy as np

grid_p, rep_p, obj_p, cams_p, out_p = sys.argv[1:6]
RAD = float(sys.argv[6]) if len(sys.argv) > 6 else 40.0
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "naboo", "tools"))
import ground_repair as gr

g = np.load(grid_p)["grid"].astype(np.float64)
r = np.load(rep_p)
g2 = g.copy(); g2[:, :, 2] = r["z"]
cells = r["cells"].astype(bool); field = r["field"] if r["field"].ndim >= 2 else None
fill = {"cell": r["fill_cell"], "tri": r["fill_tri"], "kind": r["fill_kind"]} if "fill_cell" in r.files else None
if obj_p.endswith(".pkl"):
    OBJ = pickle.load(open(obj_p, "rb"))[0]
else:
    OBJ = np.load(obj_p)
OBJ = np.asarray(OBJ, np.float64).reshape(-1, 3, 3)
cams = json.load(open(cams_p))
UPM = float(cams["units_per_metre"]); ORG = np.array(cams["origin_m"], np.float64)
C = np.array([np.array(c["pos"], np.float64) / UPM + ORG for c in cams["cams"]])
x0, y0 = g[0, 0, 0], g[0, 0, 1]
H, W = g.shape[:2]

# cells near any camera
near = np.zeros((H - 1, W - 1), bool)
for c in C:
    i0 = max(int(c[0] - x0 - RAD), 0); i1 = min(int(c[0] - x0 + RAD), W - 2)
    j0 = max(int(c[1] - y0 - RAD), 0); j1 = min(int(c[1] - y0 + RAD), H - 2)
    near[j0:j1 + 1, i0:i1 + 1] = True
moved = np.abs(g2[:, :, 2] - g[:, :, 2]) > 0.02
jj, ii = np.nonzero(near & ~cells)
a = g2[jj, ii]; b = g2[jj, ii + 1]; d = g2[jj + 1, ii + 1]; cc = g2[jj + 1, ii]
T = np.concatenate([np.stack([a, b, cc], 1), np.stack([b, d, cc], 1)])
mv = moved[jj, ii] | moved[jj, ii + 1] | moved[jj + 1, ii + 1] | moved[jj + 1, ii]
MV = np.concatenate([mv, mv])
sub = cells & near
F, Wl = gr.cliff_mesh(g2, sub, field, fill)
F = np.asarray(F, np.float64).reshape(-1, 3, 3); Wl = np.asarray(Wl, np.float64).reshape(-1, 3, 3)
oc = OBJ.mean(1)
keep = np.zeros(len(OBJ), bool)
for c in C:
    keep |= (np.abs(oc[:, 0] - c[0]) < RAD) & (np.abs(oc[:, 1] - c[1]) < RAD)
# long triangles (quay walls) whose centre is far away but which pass near a camera
big = ~keep & (np.ptp(OBJ[:, :, 0], 1) + np.ptp(OBJ[:, :, 1], 1) > 2 * RAD)
for c in C:
    keep |= big & (OBJ[:, :, 0].min(1) < c[0] + RAD) & (OBJ[:, :, 0].max(1) > c[0] - RAD) & \
        (OBJ[:, :, 1].min(1) < c[1] + RAD) & (OBJ[:, :, 1].max(1) > c[1] - RAD)
np.savez_compressed(out_p, ground=T[~MV].astype(np.float32), repaired=np.concatenate([T[MV], F]).astype(np.float32),
                    sides=Wl.astype(np.float32), objects=OBJ[keep].astype(np.float32))
print("ground %d repaired %d sides %d objects %d" % ((~MV).sum(), MV.sum() + len(F), len(Wl), keep.sum()))
