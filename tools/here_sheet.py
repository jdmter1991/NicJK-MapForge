"""Contact sheets of /here screenshots, optionally next to Blender reference renders.
  py here_sheet.py <cams.json> <game_mod_dir> <out_prefix> [ref_dir] [per_sheet] [tile_w]
Without ref_dir: a grid of the game screenshots, numbered. With ref_dir: one row per mark, game | source."""
import sys, os, json
from PIL import Image, ImageDraw

cams = json.load(open(sys.argv[1]))["cams"]
mod, prefix = sys.argv[2], sys.argv[3]
ref = sys.argv[4] if len(sys.argv) > 4 and sys.argv[4] != "-" else None
per = int(sys.argv[5]) if len(sys.argv) > 5 else (6 if ref else 20)
tw = int(sys.argv[6]) if len(sys.argv) > 6 else (900 if ref else 480)
th = tw * 9 // 16


def tile(path, label):
    im = Image.new("RGB", (tw, th), (40, 0, 40))
    if path and os.path.isfile(path):
        im = Image.open(path).convert("RGB").resize((tw, th), Image.LANCZOS)
    d = ImageDraw.Draw(im)
    d.rectangle([0, 0, 8 * len(label) + 8, 16], fill=(0, 0, 0))
    d.text((4, 2), label, fill=(255, 255, 0))
    return im


outs = []
for s in range(0, len(cams), per):
    chunk = cams[s:s + per]
    if ref:
        sheet = Image.new("RGB", (tw * 2 + 6, len(chunk) * (th + 6)), (20, 20, 20))
        for i, c in enumerate(chunk):
            sheet.paste(tile(os.path.join(mod, c["shot"]), "%s game %s" % (c["name"], c.get("note", ""))), (0, i * (th + 6)))
            sheet.paste(tile(os.path.join(ref, "ref_%s.png" % c["name"]), "%s source" % c["name"]), (tw + 6, i * (th + 6)))
    else:
        cols = 4
        rows = (len(chunk) + cols - 1) // cols
        sheet = Image.new("RGB", (cols * (tw + 4), rows * (th + 4)), (20, 20, 20))
        for i, c in enumerate(chunk):
            sheet.paste(tile(os.path.join(mod, c["shot"]), c["name"]), ((i % cols) * (tw + 4), (i // cols) * (th + 4)))
    p = "%s_%02d.jpg" % (prefix, s // per + 1)
    sheet.save(p, quality=88)
    outs.append(p)
print("\n".join(outs))
