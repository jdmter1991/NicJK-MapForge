"""Quake 1 textures → Jedi Academy images and shaders, in two material profiles.

CLASSIC_QUAKE: the map's own miptex pixels through the Quake palette (fullbright palette entries become a glow
               layer, exactly like the software renderer draws them).
NQUAKE_HD:     the genuine replacement texture from the installed nQuake / ezQuake texture packs when one exists
               for that name (map folder first, then the shared folder); otherwise the classic texture, recorded
               as a fallback in the material report. Nothing is ever upscaled and called HD.

Image and shader names are namespaced by the package (textures/<pack>/<name>), so a classic and an HD build of
the same map can be installed side by side."""
import io, os, re
import numpy as np
from PIL import Image

FULLBRIGHT_FIRST = 224


def safe_name(n):
    """Quake texture name → file-system and shader-safe name"""
    s = n.lower().replace('*', 'star_').replace('+', 'plus_').replace('{', 'fence_').replace('#', 'star_')
    return re.sub(r'[^a-z0-9_\-]', '_', s)


def kind_of(n):
    n = n.lower()
    if n.startswith('sky'):
        return 'sky'
    if n.startswith('*'):
        if 'lava' in n: return 'lava'
        if 'slime' in n: return 'slime'
        if 'tele' in n: return 'teleport'
        return 'water'
    if n.startswith('+'):
        return 'anim'
    if n.startswith('{'):
        return 'fence'
    if n in ('trigger', 'trigger_tex'):
        return 'trigger'
    if n == 'clip':
        return 'clip'
    if n in ('skip', 'hint', 'hintskip'):
        return 'skip'
    return 'normal'


class Palette:
    def __init__(self, data):
        self.rgb = np.frombuffer(data[:768], np.uint8).reshape(256, 3).copy()

    def image(self, px, transparent_255=False):
        rgb = self.rgb[px]
        if transparent_255:
            a = np.where(px == 255, 0, 255).astype(np.uint8)
            return Image.fromarray(np.dstack([rgb, a]), 'RGBA')
        return Image.fromarray(rgb, 'RGB')

    def luma(self, px):
        m = px >= FULLBRIGHT_FIRST
        if not m.any():
            return None
        rgb = np.where(m[..., None], self.rgb[px], 0).astype(np.uint8)
        return Image.fromarray(rgb, 'RGB')


class HdSource:
    """genuine nQuake/ezQuake replacement textures: textures/<map>/<name>, then textures/<name>, then
    textures/bmodels; ezQuake names liquids with '#' instead of '*'."""
    EXT = ('.png', '.tga', '.jpg', '.jpeg')

    def __init__(self, sources):
        self.index = {}
        for s in sources:      # later sources override earlier ones
            for n in s.names():
                if not n.startswith('textures/'):
                    continue
                base, ext = os.path.splitext(n)
                if ext not in self.EXT:
                    continue
                self.index[base] = (s, n)

    def find(self, mapname, texname):
        names = [texname.lower()]
        if texname.startswith('*'):
            names.append('#' + texname[1:].lower())
        for t in names:
            for p in ('textures/%s/%s' % (mapname, t), 'textures/%s' % t, 'textures/bmodels/%s' % t):
                if p in self.index:
                    return self.index[p]
        return None

    def read_image(self, hit):
        s, n = hit
        return Image.open(io.BytesIO(s.read(n)))

    def find_luma(self, mapname, texname):
        for t in ([texname.lower()] + (['#' + texname[1:].lower()] if texname.startswith('*') else [])):
            for p in ('textures/%s/%s_luma' % (mapname, t), 'textures/%s_luma' % t, 'textures/bmodels/%s_luma' % t):
                if p in self.index:
                    return self.index[p]
        return None


def _pow2(n):
    p = 1
    while p < n:
        p *= 2
    return p


def _save(img, path):
    """the engine refuses images whose sides are not powers of two: such images are resized up to the next power of
    two (texture coordinates are normalised, so the mapping on the walls does not change)"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if img.mode not in ('RGB', 'RGBA'):
        img = img.convert('RGBA' if 'A' in img.getbands() or img.mode == 'P' else 'RGB')
    w, h = img.size
    if (_pow2(w), _pow2(h)) != (w, h):
        img = img.resize((_pow2(w), _pow2(h)), Image.NEAREST if max(w, h) <= 256 else Image.LANCZOS)
    img.save(path)


class MaterialBuilder:
    """writes the images of one package and returns the shader text; `report` lists every texture's source"""

    def __init__(self, pack, profile, out_dir, palette, hd=None, mapname='', water_alpha=1.0, quake_light=True, steady_lights=False):
        self.pack = pack
        self.profile = profile
        self.out = out_dir
        self.pal = palette
        self.hd = hd
        self.mapname = mapname
        self.water_alpha = water_alpha
        self.steady_lights = steady_lights
        self.done = {}
        self.report = []
        self.shaders = {}
        # Quake lightmaps (lightimport.py): 128 means the texture as it is, so the texture is drawn twice as bright over
        # the lightmap (GL_DST_COLOR GL_SRC_COLOR = 2 x texture x lightmap), exactly as Quake's overbright lighting
        self.blend = 'GL_DST_COLOR GL_SRC_COLOR' if quake_light else 'GL_DST_COLOR GL_ZERO'

    def shader_name(self, texname):
        return 'textures/%s/%s' % (self.pack, safe_name(texname))

    def _img_path(self, name):
        return os.path.join(self.out, 'textures', self.pack, name)

    def _write_classic(self, tex, base, fence=False):
        img = self.pal.image(tex['pixels'], transparent_255=fence)
        _save(img, self._img_path(base + ('.png' if fence else '.tga')))
        lum = None if fence else self.pal.luma(tex['pixels'])
        if lum is not None:
            _save(lum, self._img_path(base + '_luma.tga'))
        return lum is not None

    def add(self, tex, all_textures):
        """make the images and shader of one BSP texture; returns its shader name"""
        name = tex['name']
        if name in self.done:
            return self.done[name]
        sn = self.shader_name(name)
        self.done[name] = sn
        k = kind_of(name)
        base = safe_name(name)
        if k in ('trigger', 'clip', 'skip'):
            self.shaders[sn] = TOOL_SHADERS[k] % {'name': sn}
            self.report.append({'texture': name, 'kind': k, 'source': 'tool'})
            return sn
        if tex['pixels'] is None:
            self.report.append({'texture': name, 'kind': k, 'source': 'missing (no pixels in BSP)'})
            self.shaders[sn] = '%s\n{\n\tqer_editorimage textures/%s/%s\n\t{\n\t\tmap $lightmap\n\t}\n}\n' % (sn, self.pack, base)
            return sn
        src = 'classic'
        has_luma = False
        hd_hit = self.hd.find(self.mapname, name) if (self.hd and self.profile == 'nquake') else None
        if k == 'sky':
            src = self._sky(tex, base, hd_hit)
        elif hd_hit:
            img = self.hd.read_image(hd_hit)
            ext = '.png' if (img.mode in ('RGBA', 'LA', 'P') and k == 'fence') else ('.png' if hd_hit[1].endswith('.png') else '.tga' if hd_hit[1].endswith('.tga') else '.jpg')
            if ext == '.jpg' and (_pow2(img.size[0]), _pow2(img.size[1])) == img.size:
                os.makedirs(os.path.dirname(self._img_path(base + ext)), exist_ok=True)
                open(self._img_path(base + ext), 'wb').write(hd_hit[0].read(hd_hit[1]))
            elif ext == '.jpg':
                _save(img.convert('RGB'), self._img_path(base + '.tga'))
            else:
                _save(img, self._img_path(base + ext))
            lh = self.hd.find_luma(self.mapname, name)
            if lh:
                limg = self.hd.read_image(lh)
                _save(limg.convert('RGB'), self._img_path(base + '_luma.tga'))
                has_luma = True
            src = 'nquake:' + hd_hit[0].path.split('\\')[-1] + '|' + hd_hit[1]
        else:
            has_luma = self._write_classic(tex, base, fence=(k == 'fence'))
            if self.profile == 'nquake':
                src = 'classic (no nQuake replacement)'
        if k != 'sky' and src.startswith('classic') and k != 'fence':
            pass
        self.report.append({'texture': name, 'kind': k, 'source': src, 'size': [tex['w'], tex['h']]})
        img = 'textures/%s/%s' % (self.pack, base)
        if k == 'anim' and self.steady_lights and has_luma and not any(t['name'] == '+a' + name[2:] for t in all_textures):
            # a glowing animated light (no '+a' switch set): drawn steady on the frame the map uses, as the
            # light styles are (r_flatlightstyles look), instead of pulsing through its frames
            k = 'plain'
        if k == 'anim':
            frames = self._anim_frames(name, all_textures)
            lumas = [has_luma]
            for f in frames[1:]:
                fb = safe_name(f['name'])
                hit = self.hd.find(self.mapname, f['name']) if (self.hd and self.profile == 'nquake') else None
                fl_ = False
                if hit:
                    im = self.hd.read_image(hit); _save(im.convert('RGB'), self._img_path(fb + '.tga'))
                    lh = self.hd.find_luma(self.mapname, f['name'])
                    if lh:
                        _save(self.hd.read_image(lh).convert('RGB'), self._img_path(fb + '_luma.tga')); fl_ = True
                elif f['pixels'] is not None:
                    fl_ = self._write_classic(f, fb)
                lumas.append(fl_)
            fl = ' '.join('textures/%s/%s' % (self.pack, safe_name(f['name'])) for f in frames)
            self.shaders[sn] = ANIM_SHADER % {'double': DOUBLE_STAGE, 'double_eq': DOUBLE_STAGE_EQ, 'name': sn, 'img': img, 'frames': fl, 'blend': self.blend}
            if any(lumas):
                # the glowing (fullbright) pixels animate with the frames, as in Quake
                for f, has in zip(frames, lumas):
                    if not has:
                        _save(Image.new('RGB', (8, 8)), self._img_path(safe_name(f['name']) + '_luma.tga'))
                ll = ' '.join('textures/%s/%s_luma' % (self.pack, safe_name(f['name'])) for f in frames)
                self.shaders[sn] = self.shaders[sn].rstrip()[:-1] + '\t{\n\t\tanimMap 5 %s\n\t\tblendFunc GL_ONE GL_ONE\n\t}\n}\n' % ll
        elif k in ('water', 'slime', 'lava', 'teleport'):
            self.shaders[sn] = liquid_shader(sn, img, k, self.water_alpha)
        elif k == 'sky':
            self.shaders[sn] = SKY_SHADER % {'name': sn, 'img': img}
        elif k == 'fence':
            self.shaders[sn] = FENCE_SHADER % {'double': DOUBLE_STAGE, 'double_eq': DOUBLE_STAGE_EQ, 'name': sn, 'img': img, 'blend': self.blend}
        elif has_luma:
            self.shaders[sn] = LUMA_SHADER % {'double': DOUBLE_STAGE, 'double_eq': DOUBLE_STAGE_EQ, 'name': sn, 'img': img, 'blend': self.blend}
        else:
            self.shaders[sn] = PLAIN_SHADER % {'double': DOUBLE_STAGE, 'double_eq': DOUBLE_STAGE_EQ, 'name': sn, 'img': img, 'blend': self.blend}
        return sn

    def _anim_frames(self, name, all_textures):
        stem = name[2:]
        bykey = {t['name']: t for t in all_textures}
        seq = '0123456789' if name[1] in '0123456789' else 'abcdefghij'
        frames = []
        for c in seq:
            t = bykey.get('+' + c + stem)
            if t is None:
                break
            frames.append(t)
        if not frames:
            frames = [bykey[name]]
        i = next((j for j, f in enumerate(frames) if f['name'] == name), 0)
        return frames[i:] + frames[:i]

    def _sky(self, tex, base, hd_hit):
        """two sky layers: the solid back layer and the alpha-tested cloud layer that scrolls over it"""
        if hd_hit and self.hd:
            solid = self.hd.find(self.mapname, tex['name'] + '_solid')
            alpha = self.hd.find(self.mapname, tex['name'] + '_alpha')
            full = self.hd.read_image(hd_hit).convert('RGB')
            if solid is not None:
                s_img = self.hd.read_image(solid).convert('RGB')
            else:
                w, h = full.size; s_img = full.crop((w // 2, 0, w, h))
            if alpha is not None:
                a_img = self.hd.read_image(alpha)
                if a_img.mode != 'RGBA':
                    a_img = _black_to_alpha(a_img.convert('RGB'))
            else:
                w, h = full.size; a_img = _black_to_alpha(full.crop((0, 0, w // 2, h)))
            _save(s_img, self._img_path(base + '_solid.tga'))
            _save(a_img, self._img_path(base + '_alpha.png'))
            return 'nquake:' + hd_hit[1]
        px = tex['pixels']
        h, w = px.shape
        front = px[:, :w // 2]; back = px[:, w // 2:]
        _save(self.pal.image(back), self._img_path(base + '_solid.tga'))
        rgb = self.pal.rgb[front]
        a = np.where(front == 0, 0, 255).astype(np.uint8)
        _save(Image.fromarray(np.dstack([rgb, a]), 'RGBA'), self._img_path(base + '_alpha.png'))
        return 'classic' if self.profile == 'classic' else 'classic (no nQuake replacement)'

    def shader_text(self, extra=''):
        head = '// %s: Quake 1 materials (%s profile), written by NicJK MapForge\n\n' % (self.pack, self.profile)
        return head + COMMON_SHADERS % {'pack': self.pack} + '\n'.join(self.shaders[k] for k in sorted(self.shaders)) + extra


def _black_to_alpha(img):
    a = np.asarray(img.convert('RGB')).astype(np.float32)
    lum = a.max(axis=2)
    alpha = np.clip(lum * 4.0, 0, 255).astype(np.uint8)
    return Image.fromarray(np.dstack([a.astype(np.uint8), alpha]), 'RGBA')


def liquid_shader(sn, img, k, water_alpha):
    parm = {'water': 'water', 'slime': 'slime', 'lava': 'lava', 'teleport': None}[k]
    lines = [sn, '{', '\tqer_editorimage %s' % img, '\tq3map_globaltexture', '\tsurfaceparm nolightmap',
             '\tsurfaceparm noimpact' if k in ('lava', 'teleport') else '\tsurfaceparm nomarks',
             '\tsurfaceparm trans', '\tsurfaceparm nonsolid']
    if parm:
        lines.append('\tsurfaceparm %s' % parm)
    lines.append('\tcull disable')
    alpha = water_alpha if k in ('water', 'slime') else 1.0
    lines += ['\t{', '\t\tmap %s' % img, '\t\ttcMod turb 0 0.07 0 0.12']
    if alpha < 0.99:
        lines += ['\t\tblendFunc GL_SRC_ALPHA GL_ONE_MINUS_SRC_ALPHA', '\t\talphaGen const %.2f' % alpha]
    lines += ['\t\trgbGen identity', '\t}', '}', '']
    return '\n'.join(lines)


COMMON_SHADERS = """textures/%(pack)s/caulk
{
	qer_editorimage textures/%(pack)s/caulk
	surfaceparm nodraw
	surfaceparm nolightmap
	surfaceparm nomarks
}

textures/%(pack)s/liquid_hidden_water
{
	surfaceparm nodraw
	surfaceparm nolightmap
	surfaceparm nonsolid
	surfaceparm trans
	surfaceparm water
}

textures/%(pack)s/liquid_hidden_slime
{
	surfaceparm nodraw
	surfaceparm nolightmap
	surfaceparm nonsolid
	surfaceparm trans
	surfaceparm slime
}

textures/%(pack)s/liquid_hidden_lava
{
	surfaceparm nodraw
	surfaceparm nolightmap
	surfaceparm nonsolid
	surfaceparm trans
	surfaceparm lava
}

textures/%(pack)s/liquid_hidden_teleport
{
	surfaceparm nodraw
	surfaceparm nolightmap
	surfaceparm nonsolid
	surfaceparm trans
}

textures/%(pack)s/origin
{
	surfaceparm nodraw
	surfaceparm nolightmap
	surfaceparm nonsolid
	surfaceparm trans
	surfaceparm origin
}

"""

TOOL_SHADERS = {
    'trigger': '%(name)s\n{\n\tsurfaceparm nodraw\n\tsurfaceparm nolightmap\n\tsurfaceparm nonsolid\n\tsurfaceparm trans\n\tsurfaceparm nomarks\n\tsurfaceparm trigger\n}\n',
    'clip': '%(name)s\n{\n\tsurfaceparm nodraw\n\tsurfaceparm nolightmap\n\tsurfaceparm nonsolid\n\tsurfaceparm trans\n\tsurfaceparm nomarks\n\tsurfaceparm noimpact\n\tsurfaceparm playerclip\n}\n',
    'skip': '%(name)s\n{\n\tsurfaceparm nodraw\n\tsurfaceparm nolightmap\n\tsurfaceparm nonsolid\n\tsurfaceparm trans\n}\n',
}

LUMA_SHADER = """%(name)s
{
	qer_editorimage %(img)s
	{
		map $lightmap
	}
	{
		map %(img)s
		blendFunc %(blend)s
	}
%(double)s	{
		map %(img)s_luma
		blendFunc GL_ONE GL_ONE
	}
}
"""

# lightmaps are stored at half (lightimport LIGHTMAP_SCALE): this stage doubles what the lightmap x texture
# stage drew, so light can reach 4 x the texture before it clips (Quake's bright light styles go above 2 x)
DOUBLE_STAGE = '\t{\n\t\tmap $whiteimage\n\t\tblendFunc GL_DST_COLOR GL_ONE\n\t}\n'
DOUBLE_STAGE_EQ = '\t{\n\t\tmap $whiteimage\n\t\tblendFunc GL_DST_COLOR GL_ONE\n\t\tdepthFunc equal\n\t}\n'

ANIM_SHADER = """%(name)s
{
	qer_editorimage %(img)s
	{
		map $lightmap
	}
	{
		animMap 5 %(frames)s
		blendFunc %(blend)s
	}
%(double)s}
"""

FENCE_SHADER = """%(name)s
{
	qer_editorimage %(img)s
	surfaceparm trans
	surfaceparm alphashadow
	cull disable
	{
		map %(img)s
		alphaFunc GE128
		depthWrite
	}
	{
		map $lightmap
		blendFunc GL_DST_COLOR GL_SRC_COLOR
		depthFunc equal
	}
%(double_eq)s}
"""

PLAIN_SHADER = """%(name)s
{
	qer_editorimage %(img)s
	{
		map $lightmap
	}
	{
		map %(img)s
		blendFunc %(blend)s
	}
%(double)s}
"""

SKY_SHADER = """%(name)s
{
	qer_editorimage %(img)s_solid
	surfaceparm sky
	surfaceparm noimpact
	surfaceparm nolightmap
	surfaceparm nomarks
	skyParms - 192 -
	{
		map %(img)s_solid
		tcMod scale 2 2
		tcMod scroll 0.04 0.04
	}
	{
		map %(img)s_alpha
		blendFunc GL_SRC_ALPHA GL_ONE_MINUS_SRC_ALPHA
		tcMod scale 2 2
		tcMod scroll 0.08 0.08
	}
}
"""
