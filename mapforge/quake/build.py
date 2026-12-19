"""Build one Quake 1 map for Jedi Academy / NicJK multiplayer in one material profile.

  python -m mapforge.quake.build <inventory id> --profile classic|nquake [--pack NAME] [--name MAPNAME]
                                 [--skip-compile] [--light fast|full]

Steps (each writes into work/quake/build/<pack>/): convert (.map, shaders, images, sounds), compile (q3map2
-bsp -vis -light), arena + levelshot placeholder, bot routes (multiplayer maps), pk3."""
import argparse, json, os, shutil, subprocess, sys, time, zipfile

from . import inventory as inv
from .bsp import Bsp
from .convert import MapConverter
from .pak import GameFS
from .textures import HdSource, Palette

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def log(*a):
    print(time.strftime('%H:%M:%S'), *a, flush=True)


def load_cfg():
    cfg = json.load(open(os.path.join(ROOT, 'config.json')))
    lp = os.path.join(ROOT, 'config.local.json')
    if os.path.exists(lp):
        cfg.update(json.load(open(lp)))
    return cfg


def rp(p):
    return p if os.path.isabs(p) else os.path.join(ROOT, p)


def compile_map(cfg, stage, mapname, light='fast'):
    exe = rp(cfg.get('devoq3map2', 'work/bin/mapcompiler.exe'))
    mp = os.path.join(stage, 'maps', mapname + '.map')
    thr = os.environ.get('MAPFORGE_THREADS')
    base = (['-threads', thr] if thr else []) + ['-game', 'ja', '-fs_basepath', os.path.dirname(stage), '-fs_game', os.path.basename(stage), '-fs_nohomepath']
    steps = [['-bsp', '-meta', '-patchmeta', '-samplesize', '16'],
             ['-vis', '-saveprt'] + (['-fast'] if light == 'fast' else []),
             ['-light', '-fast', '-patchshadows', '-samples', '2', '-bounce', '1', '-dirty', '-gamma', '1.6', '-nocollapse', '-nostyles'] if light == 'full'
             else ['-light', '-fast', '-patchshadows', '-gamma', '1.6', '-nocollapse', '-nostyles']]
    # the compiler reads shader definitions (nodraw, nonsolid, trans, liquids, sky ...) only from the files that
    # shaders/shaderlist.txt names; without it every surface is plain solid and drawn
    sdir = os.path.join(stage, 'shaders')
    if os.path.isdir(sdir):
        names = sorted(f[:-7] for f in os.listdir(sdir) if f.endswith('.shader'))
        open(os.path.join(sdir, 'shaderlist.txt'), 'w', newline='\n').write(''.join(n + '\n' for n in names))
    logs = []
    for st in steps:
        cmd = [exe, st[0]] + base + st[1:] + [mp]
        log('compile', ' '.join(st))
        t = time.time()
        p = subprocess.run(cmd, cwd=os.path.dirname(exe), capture_output=True, text=True, errors='replace')
        logs.append('$ ' + ' '.join(cmd) + '\n' + p.stdout + p.stderr)
        log('  %.0fs exit %d' % (time.time() - t, p.returncode))
        if p.returncode != 0 or 'ERROR' in p.stdout[-3000:]:
            open(os.path.join(stage, 'maps', mapname + '_compile.log'), 'w').write('\n'.join(logs))
            raise RuntimeError('compile %s failed, see %s_compile.log' % (st[0], mapname))
    open(os.path.join(stage, 'maps', mapname + '_compile.log'), 'w').write('\n'.join(logs))
    return '\n'.join(logs)


def make_routes(conv, bsp, stage, mapname):
    import numpy as np
    from . import botroutes
    ents = bsp.entities
    def org(e):
        try: return [float(x) for x in e.get('origin', '').split()[:3]]
        except ValueError: return None
    names = {e.get('targetname'): e for e in ents if e.get('targetname')}
    anchors = [org(e) for e in ents if e.get('classname', '').startswith(('info_player_deathmatch', 'info_player_start', 'item_', 'weapon_', 'info_player_team'))]
    teleports = []
    for e in ents:
        if e.get('classname') == 'trigger_teleport' and e.get('model', '').startswith('*') and e.get('target') in names:
            m = bsp.models[int(e['model'][1:])]
            c = ((m['mins'] + m['maxs']) / 2).tolist(); c[2] = float(m['mins'][2]) + 24
            d = org(names[e['target']])
            if d:
                teleports.append((c, d)); anchors += [c, d]
    hazards = list(conv.hazards)
    for e in ents:
        if e.get('classname') == 'trigger_hurt' and e.get('model', '').startswith('*'):
            m = bsp.models[int(e['model'][1:])]
            N = np.array([[1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0], [0, 0, 1], [0, 0, -1]], float)
            D = np.array([m['maxs'][0], -m['mins'][0], m['maxs'][1], -m['mins'][1], m['maxs'][2], -m['mins'][2]])
            hazards.append((N, D))
    anchors = [a for a in anchors if a]
    os.makedirs(os.path.join(stage, 'botroutes'), exist_ok=True)
    out = os.path.join(stage, 'botroutes', mapname + '.wnt')
    # collision for the routes: the surfaces Quake draws (they bound the playable space) of the world and of the
    # static brush entities, without liquid surfaces; doors, plats and triggers are left out (they move or are open)
    static = {0} | {int(e['model'][1:]) for e in ents if e.get('model', '').startswith('*')
                    and e.get('classname') in ('func_wall', 'func_episodegate', 'func_bossgate', 'func_detail')}
    tris = []
    for mi in static:
        m = bsp.models[mi]
        for f in range(m['firstface'], m['firstface'] + m['numfaces']):
            tn = bsp.textures[int(bsp.texinfo_tex[int(bsp.face_texinfo[f])])]['name']
            if tn.startswith('*') or tn in ('trigger', 'clip'):
                continue
            w = bsp.face_polys[f]
            for q in range(1, len(w) - 1):
                tris.append((w[0], w[q + 1], w[q]))      # Quake windings are clockwise seen from the front
    rep = botroutes.generate(np.array(tris), hazards, teleports, anchors, out, log=log)
    os.replace(out + '.json', os.path.join(stage, 'maps', mapname + '_routes.json'))
    log('  routes: %(entries)d entries, %(points)d points, anchors %(anchors_on_route)d/%(anchors)d on the route' % rep)
    return rep


def write_arena(stage, mapname, longname, types):
    os.makedirs(os.path.join(stage, 'scripts'), exist_ok=True)
    with open(os.path.join(stage, 'scripts', mapname + '.arena'), 'w', newline='\n') as fh:
        fh.write('{\nmap "%s"\nlongname "%s"\ntype "%s"\n}\n' % (mapname, longname.replace('"', "'"), types))


def make_pk3(stage, out_pk3, exclude_ext=('.map', '.prt', '.srf', '.log', '.json', '.bak')):
    os.makedirs(os.path.dirname(out_pk3), exist_ok=True)
    tmp = out_pk3 + '.tmp'
    n = 0
    with zipfile.ZipFile(tmp, 'w', zipfile.ZIP_DEFLATED) as z:
        for root, _, files in os.walk(stage):
            for f in sorted(files):
                if f.lower().endswith(exclude_ext) or f.lower() == 'shaderlist.txt':     # compiler-only list
                    continue
                if f.lower().startswith('lightmap_') and f.lower().endswith('.tga'):        # -export/-import pages
                    continue
                full = os.path.join(root, f)
                z.write(full, os.path.relpath(full, stage).replace('\\', '/')); n += 1
    os.replace(tmp, out_pk3)
    return n


def names_for(it, profile, pack=None, name=None):
    mapname = name or it['ja_name'] + ('_' + profile if it.get('dual_profile', True) else '')
    return mapname, pack or mapname


class Build:
    """one map in one profile; the steps run separately (MapForge jobs retry a failed step on its own)"""

    def __init__(self, item_id, profile, pack=None, name=None, mode='mp'):
        self.cfg = load_cfg()
        self.db = inv.load()
        self.item_id = item_id
        self.it = self.db['maps'][item_id]
        self.qroot = self.db['quake_root']
        self.profile = profile
        self.mode = mode
        self.mapname, self.pack = names_for(self.it, profile, pack, name)
        self.stage = os.path.join(ROOT, 'work', 'quake', 'build', self.pack)
        self.rep_path = os.path.join(self.stage, 'maps', self.mapname + '_report.json')
        self._bsp = None

    @property
    def bsp(self):
        if self._bsp is None:
            self._bsp = Bsp(inv.read_map(self.qroot, self.it), self.it['map'])
        return self._bsp

    def report(self):
        return json.load(open(self.rep_path)) if os.path.exists(self.rep_path) else {}

    def save_report(self, rep):
        json.dump(rep, open(self.rep_path, 'w'), indent=1)

    def status(self, **kw):
        db = inv.load()
        it = db['maps'][self.item_id]
        st = it.setdefault('status', {})
        for k, v in kw.items():
            if isinstance(v, dict):
                st.setdefault(k, {}).update(v)
            else:
                st[k] = v
        inv.save_item(self.item_id, it)

    def materials(self, fs, conv=None):
        return conv

    def step_convert(self):
        if os.path.isdir(self.stage):
            shutil.rmtree(self.stage)
        os.makedirs(os.path.join(self.stage, 'maps'))
        fs = GameFS(inv.sources_for(self.qroot, self.it))
        pal = Palette(fs.read('gfx/palette.lmp'))
        hd = HdSource(inv.hd_sources(self.qroot)) if self.profile == 'nquake' else None
        conv = MapConverter(self.bsp, self.pack, self.profile, self.stage, pal, hd=hd, mapname=self.mapname, mode=self.mode, fs=fs)
        log('convert', self.it['map'], '->', self.mapname, '(%s)' % self.profile)
        shader = conv.convert(os.path.join(self.stage, 'maps', self.mapname + '.map'))
        os.makedirs(os.path.join(self.stage, 'shaders'), exist_ok=True)
        open(os.path.join(self.stage, 'shaders', self.pack + '.shader'), 'w', newline='\n').write(shader)
        for snd in sorted(conv.ents.sounds):
            d = fs.read(snd)
            if d:
                dst = os.path.join(self.stage, 'sound', 'q1', snd[len('sound/'):])
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                open(dst, 'wb').write(d)
        b = self.bsp
        longname = ((b.entities[0].get('message') if b.entities else '') or self.it['map']).replace('\n', ' ').strip()
        longname += ' (nQuake HD)' if self.profile == 'nquake' else ' (Classic)'
        write_arena(self.stage, self.mapname, longname, 'ffa team duel powerduel' if self.it['type'] in ('dm', 'mp') else 'ffa team')
        rep = {'map': self.it['map'], 'source': self.item_id, 'ja_map': self.mapname, 'pack': self.pack, 'profile': self.profile,
               'mode': self.mode, 'bsp_version': b.version, 'stats': conv.stats, 'materials': conv.mat.report,
               'entities': [{'class': c, 'result': r, 'note': w} for c, r, w in conv.ents.report]}
        self.save_report(rep)
        log('  brushes %(brushes)d, sides %(sides)d (%(textured_sides)d textured)' % conv.stats)
        hd_n = sum(1 for m in conv.mat.report if str(m.get('source', '')).startswith('nquake'))
        self.status(converted={self.profile: time.strftime('%Y-%m-%d %H:%M')},
                    materials={self.profile: '%d textures, %d nQuake HD' % (len(conv.mat.report), hd_n)})
        return rep

    def step_compile(self, light='fast'):
        compile_map(self.cfg, self.stage, self.mapname, light)
        ok = os.path.exists(os.path.join(self.stage, 'maps', self.mapname + '.bsp'))
        rep = self.report(); rep['compiled'] = ok; self.save_report(rep)
        self.status(compiled={self.profile: ok})
        return ok

    def step_lightmaps(self):
        """Quake's own baked light (and coloured light) into the compiled lightmaps"""
        r = subprocess.run([sys.executable, '-u', '-m', 'mapforge.quake.lightimport', self.item_id, '--profile', self.profile],
                           cwd=ROOT, capture_output=True, text=True, errors='replace')
        print(r.stdout[-2000:], r.stderr[-2000:])
        if r.returncode != 0:
            raise RuntimeError('lightmap transfer failed')
        self.status(lightmaps={self.profile: 'Quake baked light'})
        return True

    def step_routes(self):
        if self.it['type'] not in ('dm', 'mp', 'ctf'):
            log('no bot routes for a %s map' % self.it['type'])
            return None
        import numpy as np
        from .brushes import model_volumes
        class H: hazards = []
        h = H()
        for c, poly in model_volumes(self.bsp, 0):
            if c in (-3, -4, -5):
                h.hazards.append((np.array([f[1] for f in poly.faces]), np.array([f[2] for f in poly.faces])))
        r = make_routes(h, self.bsp, self.stage, self.mapname)
        rep = self.report(); rep['bot_routes'] = r; self.save_report(rep)
        self.status(bot_routes='generated: %d entries, %d/%d spawns+items on the route; not validated in game yet' % (
            r['entries'], r['anchors_on_route'], r['anchors']))
        return r

    def step_package(self):
        # level shot: a chosen view in work/quake/levelshots/<map>.jpg if there is one, else the first test shot;
        # cropped to 4:3 around the centre (the menus show level shots at 4:3) and stored at 512 x 512
        picked = os.path.join(ROOT, 'work', 'quake', 'levelshots', self.mapname + '.jpg')
        shots = os.path.join(ROOT, 'work', 'quake', 'tests', self.mapname)
        ls = sorted(f for f in os.listdir(shots) if f.startswith('shot_')) if os.path.isdir(shots) else []
        src = picked if os.path.isfile(picked) else (os.path.join(shots, ls[0]) if ls else None)
        if src:
            from PIL import Image
            im = Image.open(src).convert('RGB')
            w, h = im.size
            if w * 3 > h * 4:
                cw = h * 4 // 3; im = im.crop(((w - cw) // 2, 0, (w - cw) // 2 + cw, h))
            os.makedirs(os.path.join(self.stage, 'levelshots'), exist_ok=True)
            im.resize((512, 512), Image.LANCZOS).save(os.path.join(self.stage, 'levelshots', self.mapname + '.jpg'), quality=92)
        pk3 = os.path.join(ROOT, 'work', 'quake', 'pk3', self.pack + '.pk3')
        n = make_pk3(self.stage, pk3)
        rep = self.report(); rep['pk3'] = pk3; rep['pk3_files'] = n; self.save_report(rep)
        log('pk3', pk3, n, 'files')
        self.status(packaged={self.profile: os.path.basename(pk3)})
        return pk3


def build(item_id, profile, pack=None, name=None, skip_compile=False, light='fast', mode='mp', routes=True):
    b = Build(item_id, profile, pack, name, mode)
    b.step_convert()
    if not skip_compile:
        b.step_compile(light)
        b.step_lightmaps()
    if routes:
        b.step_routes()
    if not skip_compile:
        b.step_package()
    return b.stage, b.mapname, b.report()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('item')
    ap.add_argument('--profile', default='classic', choices=['classic', 'nquake'])
    ap.add_argument('--pack'); ap.add_argument('--name')
    ap.add_argument('--skip-compile', action='store_true')
    ap.add_argument('--light', default='fast')
    ap.add_argument('--steps', default='all', help='all or a comma list of convert,compile,routes,package')
    a = ap.parse_args()
    if a.steps == 'all':
        stage, mapname, rep = build(a.item, a.profile, a.pack, a.name, a.skip_compile, a.light)
    else:
        b = Build(a.item, a.profile, a.pack, a.name)
        for st in a.steps.split(','):
            getattr(b, 'step_' + st)(*( [a.light] if st == 'compile' else []))
        stage = b.stage
    log('done', stage)


if __name__ == '__main__':
    main()
