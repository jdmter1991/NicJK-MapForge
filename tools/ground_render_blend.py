"""Geometry check of the Naboo ground repair, step 2 of 2 (inside Blender):
  blender -b --factory-startup -P ground_render_blend.py -- <meshes.npz> <cams.json> <out_dir> [mark ...]
Renders the meshes from ground_render_prep.py from the /here cameras with the Workbench engine: untouched ground in
grey-green, repaired ground in sand, the step cells' vertical sides in orange, the city's objects in light grey, the
waterline as a translucent blue plane. Writes <out_dir>/geo_<mark>.png."""
import sys, os, json, math
import numpy as np
import bpy

argv = sys.argv[sys.argv.index("--") + 1:]
mesh_p, cams_p, out_dir = argv[:3]
want = set(argv[3:])
D = np.load(mesh_p)
cams = json.load(open(cams_p))
UPM = float(cams["units_per_metre"]); ORG = np.array(cams["origin_m"], np.float64)
for o in list(bpy.data.objects):
    bpy.data.objects.remove(o, do_unlink=True)


def add(name, tris, color):
    tris = np.asarray(tris, np.float64).reshape(-1, 3, 3)
    if not len(tris):
        return
    me = bpy.data.meshes.new(name)
    v = tris.reshape(-1, 3)
    f = np.arange(len(v)).reshape(-1, 3)
    me.from_pydata(v.tolist(), [], f.tolist())
    me.update()
    ob = bpy.data.objects.new(name, me)
    ob.color = color
    bpy.context.scene.collection.objects.link(ob)


add("ground", D["ground"], (0.55, 0.62, 0.50, 1))
add("repaired", D["repaired"], (0.86, 0.76, 0.52, 1))
add("sides", D["sides"], (0.95, 0.45, 0.15, 1))
add("objects", D["objects"], (0.80, 0.80, 0.82, 1))
sc = bpy.context.scene
sc.render.engine = "BLENDER_WORKBENCH"
sh = sc.display.shading
sh.light = "STUDIO"; sh.color_type = "OBJECT"; sh.show_cavity = True; sh.cavity_type = "WORLD"
sh.show_shadows = True; sh.shadow_intensity = 0.35; sh.show_backface_culling = False
sc.display.light_direction = (0.45, 0.35, 0.82)
sc.render.resolution_x, sc.render.resolution_y = int(cams["size"][0]), int(cams["size"][1])
sc.render.resolution_percentage = 75
sc.render.image_settings.file_format = "PNG"
cd = bpy.data.cameras.new("cam"); cam = bpy.data.objects.new("cam", cd); sc.collection.objects.link(cam); sc.camera = cam
cd.sensor_fit = "HORIZONTAL"; cd.clip_start = 0.05; cd.clip_end = 2000
os.makedirs(out_dir, exist_ok=True)
for c in cams["cams"]:
    if want and c["name"] not in want:
        continue
    p = np.array(c["pos"], np.float64) / UPM + ORG
    cam.location = p.tolist()
    cam.rotation_euler = (math.radians(90.0 - float(c["pitch_down"])), 0.0, math.radians(float(c["yaw"]) - 90.0))
    cd.angle = math.radians(float(c.get("hfov", cams["hfov"])))
    sc.render.filepath = os.path.join(out_dir, "geo_%s.png" % c["name"])
    bpy.ops.render.render(write_still=True)
print("done")
