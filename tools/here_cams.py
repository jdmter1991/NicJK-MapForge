"""Blender reference cameras from /here marks.
  py here_cams.py <here_marks.txt> <template_cams.json> <out_cams.json> [width height] [samples]
here_marks.txt: lines written by the NicJK /here command. Current lines carry the camera of the screenshot frame:
  n, time, map, camera xyz, pitch yaw roll, fov_x fov_y, screenshot, note, eye xyz
The first version of /here (17 Dec 2026) logged the player's eye and view angles only:
  n, time, map, eye xyz, pitch yaw roll, screenshot, note
and its screenshots are third person (a drawn saber keeps the game in third person); for those the camera is
placed as the game's third-person camera with no wall in the way (cg_thirdPersonRange 100, VertOffset 16) and
the field of view of cg_fov 90 with cg_fovAspectAdjust 1 at 16:9.
template: a render_ref.py camera list of the map (units_per_metre, origin_m, frame). Cameras are named m001 ..."""
import sys, json, math

marks, template, out = sys.argv[1:4]
T = json.load(open(template))
if len(sys.argv) > 5: T["size"] = [int(sys.argv[4]), int(sys.argv[5])]
if len(sys.argv) > 6: T["samples"] = int(sys.argv[6])
W, H = T.get("size", [1920, 1080])
OLD_RANGE, OLD_VERT, OLD_FOV = 100.0, 16.0, 90.0


def hfov_from(fov, w, h):
    return math.degrees(2 * math.atan(math.tan(math.radians(fov) / 2) * 0.75 * w / h))


cams = []
for line in open(marks, encoding="utf-8", errors="replace"):
    f = line.rstrip("\n").split("\t")
    if len(f) < 6 or not f[0].strip().isdigit():
        continue
    pos = [float(v) for v in f[3].split()]
    pitch, yaw, _ = [float(v) for v in f[4].split()]
    c = {"name": "m%03d" % int(f[0])}
    if f[5].startswith("screenshots/"):
        # old line: eye and view angles; the screenshot is the third-person camera behind and above the eye
        target = [pos[0], pos[1], pos[2] + OLD_VERT]
        p, y = math.radians(pitch), math.radians(yaw)
        fwd = [math.cos(p) * math.cos(y), math.cos(p) * math.sin(y), -math.sin(p)]
        pos = [target[i] - fwd[i] * OLD_RANGE for i in range(3)]
        c.update(shot=f[5], note=f[6] if len(f) > 6 else "", hfov=hfov_from(OLD_FOV, W, H), approx=True)
    else:
        fx = float(f[5].split()[0])
        c.update(shot=f[6], note=f[7] if len(f) > 7 else "", hfov=fx)
    c.update(pos=pos, yaw=yaw if yaw <= 180 else yaw - 360, pitch_down=pitch)
    cams.append(c)
T["cams"] = cams
T["hfov"] = cams[0]["hfov"] if cams else T.get("hfov")
json.dump(T, open(out, "w"), indent=1)
print("cameras", len(cams), "hfov", round(T["hfov"], 2))
