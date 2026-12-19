"""Side-by-side pictures of a converted map and its Quake original from the same camera positions.

  python -m mapforge.quake.compare <inventory id> --pk3 <pk3> [--pk3 …] --maps a[,b] [--views 6]

Quake side: vkQuake from the install, run from a copy (work/quake/qref) so the install is never written to, with
the map's BSP. JA side: the NicJK test home (gametest.py). Both cameras stand at the same eye point (Quake player
spawn origins; eye 22 units over the origin in Quake), look the same way, FOV 90 adapted to the screen width, no
weapon or HUD. Writes work/quake/compare/<map>/ with the pairs and a sheet."""
import argparse, glob, json, math, os, shutil, subprocess, time

FPLS_FWD = 35.0
JA_EYE = 45.0      # setviewpos z to the first-person eye in NicJK (measured with viewpos)

from . import inventory as inv, gametest as gt
from .bsp import Bsp

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
QREF = os.path.join(ROOT, 'work', 'quake', 'qref')
OUT = os.path.join(ROOT, 'work', 'quake', 'compare')


def views(bsp, n):
    pts = []
    for e in bsp.entities:
        if e.get('classname') in ('info_player_deathmatch', 'info_player_start'):
            o = [float(x) for x in e.get('origin', '0 0 0').split()]
            pts.append((o, float(e.get('angle', 0))))
    if not pts:
        return []
    sel = [pts[0]]
    while len(sel) < min(n, len(pts)):
        sel.append(max((p for p in pts if p not in sel), key=lambda p: min(sum((a - b) ** 2 for a, b in zip(p[0], s[0])) for s in sel)))
    return sel


def _foreground_pid():
    import ctypes
    from ctypes import wintypes
    u = ctypes.windll.user32
    q = wintypes.DWORD()
    u.GetWindowThreadProcessId(u.GetForegroundWindow(), ctypes.byref(q))
    return q.value


def type_into(pid, *texts):
    """Type text into the window of process pid, one key at a time, checking before every key that this window
    still has the keyboard; stops (False) as soon as another window is in front, so nothing lands elsewhere."""
    import ctypes
    u = ctypes.windll.user32
    for k, text in enumerate(texts):
        for ch in text:
            if _foreground_pid() != pid:
                return False
            vk = u.VkKeyScanW(ord(ch))
            if vk == -1:
                continue
            code, shift = vk & 0xFF, (vk >> 8) & 1
            if shift:
                u.keybd_event(0x10, 0, 0, 0)
            u.keybd_event(code, 0, 0, 0); u.keybd_event(code, 0, 2, 0)
            if shift:
                u.keybd_event(0x10, 0, 2, 0)
            time.sleep(0.03)
        time.sleep(0.5)
    return True


def quake_shots(qroot, it, vs, out, flat=True):
    """vkQuake screenshots at the views (eye = origin + 22, pitch 0). vkQuake defers a 'map' given during startup
    until after every other startup command, so the map is started from the command line and the camera script is
    typed into the console once the map runs, only while the vkQuake window is in front (type_into)."""
    gdir = os.path.join(QREF, 'id1')
    os.makedirs(os.path.join(gdir, 'maps'), exist_ok=True)
    data = inv.read_map(qroot, it)
    open(os.path.join(gdir, 'maps', it['map'] + '.bsp'), 'wb').write(data)
    # coloured light kept inside the BSP (BSPX RGBLIGHTING) is shown by vkQuake only from a .lit file next to it
    from .lightimport import bspx_lump
    import struct as _st
    rgb = bspx_lump(data, b'RGBLIGHTING')
    litp = os.path.join(gdir, 'maps', it['map'] + '.lit')
    if rgb is not None:
        open(litp, 'wb').write(b'QLIT' + _st.pack('<i', 1) + rgb)
    elif os.path.exists(litp):
        os.remove(litp)
    for old in glob.glob(os.path.join(gdir, '*.png')) + glob.glob(os.path.join(gdir, '*.tga')) + glob.glob(os.path.join(gdir, '*.jpg')):
        os.remove(old)
    w = ';'.join(['wait'] * 30)
    lines = ['toggleconsole', 'host_maxfps 60', 'r_flatlightstyles %d' % (1 if flat else 0), 'r_drawviewmodel 0', 'crosshair 0', 'viewsize 120', 'fov 90', 'fov_adapt 1',
             'con_notifytime 0', 'scr_showfps 0', 'scr_clock 0', 'noclip', w, w]
    for o, yaw in vs:
        sp = 'setpos %g %g %g 0 %g 0' % (o[0], o[1], o[2], yaw)
        lines += [sp, w, sp, 'wait', sp, 'wait', 'viewpos', 'screenshot', w]
    lines += [w, 'quit']
    open(os.path.join(gdir, 'mf_compare.cfg'), 'w').write('\n'.join(lines) + '\n')
    args = [os.path.join(QREF, 'vkQuake.exe'), '-basedir', '.', '-window', '-width', '1280', '-height', '720',
            '-nosound', '-condebug', '+map', it['map']]
    from .ezref import bring_front
    p = subprocess.Popen(args, cwd=QREF)
    time.sleep(20)                       # the map (ray-tracing setup included) loads
    typed = False
    for _ in range(20):                  # only ever types while vkQuake's own window has the keyboard
        bring_front(p.pid); time.sleep(1.0)
        if type_into(p.pid, '`', 'exec mf_compare.cfg\r'):
            typed = True
            break
        time.sleep(3)
    if not typed:
        p.kill()
        raise RuntimeError('vkQuake never became the foreground window; nothing was typed')
    t0 = time.time()
    while p.poll() is None and time.time() - t0 < 180:
        time.sleep(3)
        bring_front(p.pid)
    if p.poll() is None:
        p.kill()
    shots = sorted(glob.glob(os.path.join(gdir, '*.png')) + glob.glob(os.path.join(gdir, '*.tga')) + glob.glob(os.path.join(gdir, '*.jpg')),
                   key=os.path.getmtime)
    got = []
    for i, s in enumerate(shots, 1):
        d = os.path.join(out, 'quake_%02d%s' % (i, os.path.splitext(s)[1]))
        shutil.copy2(s, d); got.append(d)
    return got


def ja_shots(pk3s, m, vs, out, extra=(), renderer='rd-vulkant', spectator=False):
    """NicJK screenshots at the same eye points: the JA eye is JA_EYE over the setviewpos z, Quake's 22 over its origin"""
    gt.sync_engine(gt.STEAM)
    for old in glob.glob(os.path.join(gt.HOME, 'base', '*.pk3')):
        os.remove(old)
    for p in pk3s:
        shutil.copy2(p, os.path.join(gt.HOME, 'base', os.path.basename(p)))
    shots = os.path.join(gt.HOME, 'nicjk', 'screenshots')
    os.makedirs(shots, exist_ok=True)
    before = set(glob.glob(os.path.join(shots, '*')))
    # in the game (a spectator ignores setviewpos), floating (noclip), first person with the saber hidden; the eye is
    # the eye is JA_EYE units over the setviewpos z in JA and 22 over the origin in Quake
    # spectator: a free camera with no player model or saber in the picture (level shots)
    team = ['team spectator', 'wait 1500'] if spectator else ['team free', 'wait 1500', 'god', 'noclip', 'cg_fpls 1']
    fwd = 0.0 if spectator else FPLS_FWD
    cmds = ['wait 1200', 'togglemenu'] + team + ['cg_thirdperson 0', 'cg_drawGun 0',
            'cg_draw2D 0', 'cg_fov 106.26', 'cg_fovAspectAdjust 0',
            'r_lightmap 0', 'r_novis 0', 'r_nocull 0', 'r_drawentities 1'] + list(extra) + ['wait 200']
    for k, (o, yaw) in enumerate(vs):
        # the first-person saber view (cg_fpls) puts the eye FPLS_FWD units in front of the origin
        fx, fy = math.cos(math.radians(yaw)) * fwd, math.sin(math.radians(yaw)) * fwd
        cmds += ['setviewpos %g %g %g %g' % (o[0] - fx, o[1] - fy, o[2] + 22 - JA_EYE, yaw), 'wait 150', 'viewpos',
                 'screenshot mfview_%02d' % (k + 1), 'wait 100']
    cmds += ['wait 60', 'quit']
    cfg = os.path.join(gt.HOME, 'nicjk', 'mf_compare.cfg')
    open(cfg, 'w').write('\n'.join(cmds) + '\n')          # one command per line (a long vstr string is cut off)
    args = [os.path.join(gt.HOME, 'nicjk.x86_64.exe'), '+set', 'fs_basepath', gt.STEAM, '+set', 'fs_homepath', gt.HOME,
            '+set', 'fs_game', 'nicjk', '+set', 'cl_renderer', renderer, '+set', 'r_mode', '-1', '+set', 'r_fullscreen', '0', '+set', 'r_ext_multisample', '0',
            '+set', 'r_customwidth', '1280', '+set', 'r_customheight', '720', '+set', 's_volume', '0', '+set', 'sv_pure', '0',
            '+set', 'sv_maxclients', '8', '+set', 'g_gametype', '0', '+set', 'net_port', '29195', '+set', 'com_maxfps', '60',
            '+set', 'bot_minplayers', '0', '+set', 'logfile', '2', '+devmap', m, '+exec', 'mf_compare.cfg']
    try:
        subprocess.run(args, cwd=gt.HOME, timeout=300)
    except subprocess.TimeoutExpired:
        pass
    got = []
    for k in range(len(vs)):
        s = os.path.join(shots, 'mfview_%02d.jpg' % (k + 1))
        d = os.path.join(out, 'ja_%s_%02d.jpg' % (m, k + 1))
        if os.path.exists(s):
            shutil.move(s, d); got.append(d)
        else:
            got.append(None)
    return got


def sheet(rows, path, labels):
    from PIL import Image, ImageDraw
    W, H = 640, 360
    cols = len(rows[0]) if rows else 1
    im = Image.new('RGB', (cols * W, len(rows) * H + 24), (20, 20, 24))
    dr = ImageDraw.Draw(im)
    for c, l in enumerate(labels):
        dr.text((c * W + 8, 6), l, fill=(230, 230, 230))
    for r, row in enumerate(rows):
        for c, f in enumerate(row):
            if f and os.path.exists(f):
                im.paste(Image.open(f).convert('RGB').resize((W, H)), (c * W, 24 + r * H))
    im.save(path, quality=88)
    return path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('item'); ap.add_argument('--pk3', action='append', required=True)
    ap.add_argument('--maps', required=True); ap.add_argument('--views', type=int, default=6)
    ap.add_argument('--steady', action='store_true', help='vkQuake with r_flatlightstyles 1 (styles not animated)')
    a = ap.parse_args()
    db = inv.load(); it = db['maps'][a.item]
    bsp = Bsp(inv.read_map(db['quake_root'], it), it['map'])
    vs = views(bsp, a.views)
    out = os.path.join(OUT, it['map'])
    shutil.rmtree(out, ignore_errors=True); os.makedirs(out)
    mine = gt.take_bench('quake/JA comparison ' + it['map'])
    try:
        q = quake_shots(db['quake_root'], it, vs, out, flat=a.steady)
        js = {m: ja_shots(a.pk3, m, vs, out) for m in a.maps.split(',')}
    finally:
        gt.lock_remove(mine)
    maps = a.maps.split(',')
    rows = [[q[i] if i < len(q) else None] + [js[m][i] if i < len(js[m]) else None for m in maps] for i in range(len(vs))]
    p = sheet(rows, os.path.join(out, 'compare_sheet.jpg'), ['Quake (vkQuake)'] + maps)
    json.dump({'views': vs, 'quake': q, 'ja': js}, open(os.path.join(out, 'compare.json'), 'w'), indent=1)
    print('sheet', p, 'quake shots', len(q), {m: len(v) for m, v in js.items()})


if __name__ == '__main__':
    main()
