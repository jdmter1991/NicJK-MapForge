"""Reference screenshots of a Quake map in ezQuake (the player's own QuakeWorld client), fully automatic.

  python -m mapforge.quake.ezref <inventory id> --demo "demos/<demo>.mvd" [--views views.json]

ezQuake can only place a camera freely while playing a demo (cam_lockpos / cam_pos_* / cam_angles_*), so the map is
shown through one of the player's own demos recorded on it. The script:
  - backs up ezQuake's config (and history) and restores them afterwards, removes its own .cfg files and moves the
    screenshots out of the install, so the Quake install ends as it was;
  - starts ezquake.exe from the install with the camera script (via the f_demostart hook), never minimising and
    never sleeping when unfocused, and brings its window to the front (ezQuake draws nothing while minimised, which
    gave black screenshots);
  - writes work/quake/compare/<map>/ez_XX.png in the order of the views."""
import argparse, glob, json, math, os, shutil, subprocess, time

from . import inventory as inv
from .bsp import Bsp

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

FRONT_PS = r'''
Add-Type @"
using System; using System.Runtime.InteropServices;
public class W { [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
 [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int c);
 [DllImport("user32.dll")] public static extern void keybd_event(byte k, byte s, uint f, UIntPtr e); }
"@
$p = Get-Process -Id %d -ErrorAction SilentlyContinue
for ($i = 0; $i -lt 60 -and $p -and $p.MainWindowHandle -eq 0; $i++) { Start-Sleep -Milliseconds 500; $p.Refresh() }
if ($p -and $p.MainWindowHandle -ne 0) {
  [W]::keybd_event(0x12, 0, 0, [UIntPtr]::Zero); [W]::keybd_event(0x12, 0, 2, [UIntPtr]::Zero)
  [W]::ShowWindow($p.MainWindowHandle, 9) | Out-Null
  [W]::SetForegroundWindow($p.MainWindowHandle) | Out-Null
  'front'
} else { 'no window' }
'''


LOGS_BEFORE = set()


def window_rect(pid):
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    found = []

    def cb(h, _):
        p = wintypes.DWORD()
        user32.GetWindowThreadProcessId(h, ctypes.byref(p))
        if p.value == pid and user32.IsWindowVisible(h):
            found.append(h)
        return True
    user32.EnumWindows(ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)(cb), 0)
    if not found:
        return None
    r = wintypes.RECT(); pt = wintypes.POINT(0, 0)
    user32.GetClientRect(found[0], ctypes.byref(r))
    user32.ClientToScreen(found[0], ctypes.byref(pt))
    return (pt.x, pt.y, pt.x + r.right, pt.y + r.bottom)


def bring_front(pid):
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    hs = []

    def cb(h, _):
        q = wintypes.DWORD()
        user32.GetWindowThreadProcessId(h, ctypes.byref(q))
        if q.value == pid and user32.IsWindowVisible(h):
            hs.append(h)
        return True
    user32.EnumWindows(ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)(cb), 0)
    for h in hs[:1]:
        if user32.GetForegroundWindow() != h:
            user32.keybd_event(0x12, 0, 0, 0); user32.keybd_event(0x12, 0, 2, 0)
            user32.ShowWindow(h, 9)
            user32.SetForegroundWindow(h)


def grab_views(p, qroot, n, out):
    """follow ezQuake's console log; at each MFVIEW_k line capture the client area of its window"""
    # DXGI desktop duplication (dxcam): it sees fullscreen OpenGL games, which the GDI screen grab shows black
    from PIL import Image
    import ctypes, dxcam
    ctypes.windll.user32.SetProcessDPIAware()
    cam = dxcam.create(output_color='BGRA', processor_backend='numpy')
    logs = [os.path.join(qroot, 'qw', 'qconsole.log'), os.path.join(qroot, 'qconsole.log')]
    seen = set(); t0 = time.time(); last_front = 0
    while p.poll() is None and time.time() - t0 < 120 + 4 * n:
        time.sleep(0.25)
        if time.time() - last_front > 3:          # keep the game in front for the whole run
            bring_front(p.pid); last_front = time.time()
        txt = ''
        for lf in logs:
            try:
                txt += open(lf, errors='replace').read()
            except OSError:
                pass
        for k in range(n):
            if k not in seen and ('MFVIEW_%d\n' % k) in txt:
                seen.add(k)
                time.sleep(0.6)
                fr = None
                for _ in range(20):
                    fr = cam.grab()
                    if fr is not None:
                        break
                    time.sleep(0.05)
                if fr is not None:
                    Image.fromarray(fr[:, :, 2::-1].copy()).save(os.path.join(out, 'ez_%02d.png' % (k + 1)))
        if 'MFVIEW_END' in txt:
            break
    try:
        p.wait(timeout=20)
    except subprocess.TimeoutExpired:
        p.kill()


def views_for(bsp):
    """every spawn point, teleporter exit and weapon/armour/powerup spot, 96 units apart at least"""
    pts = []
    for e in bsp.entities:
        c = e.get('classname', '')
        if c in ('info_player_deathmatch', 'info_player_start', 'info_teleport_destination', 'info_intermission') or \
                c.startswith(('weapon_', 'item_artifact', 'item_armor')):
            o = [float(x) for x in e['origin'].split()]
            yaw = float(e['angle']) if 'angle' in e else (float(e['mangle'].split()[1]) if 'mangle' in e else None)
            pts.append(([o[0], o[1], o[2] + (22 if c.startswith('info_') else 40)], yaw, c))
    sel = []
    for p in pts:
        if all(math.dist(p[0], q[0]) > 96 for q in sel):
            sel.append(p)
    cx = sum(p[0][0] for p in sel) / len(sel); cy = sum(p[0][1] for p in sel) / len(sel)
    return [[o, round(yaw if yaw is not None else math.degrees(math.atan2(cy - o[1], cx - o[0])), 1), c] for o, yaw, c in sel]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('item'); ap.add_argument('--demo', required=True); ap.add_argument('--views')
    a = ap.parse_args()
    db = inv.load(); it = db['maps'][a.item]
    qroot = db['quake_root']
    qw = os.path.join(qroot, 'qw')
    bsp = Bsp(inv.read_map(qroot, it), it['map'])
    views = json.load(open(a.views)) if a.views else views_for(bsp)
    out = os.path.join(ROOT, 'work', 'quake', 'compare', it['map'])
    os.makedirs(out, exist_ok=True)
    for f in glob.glob(os.path.join(out, 'ez_*.png')):
        os.remove(f)
    json.dump(views, open(os.path.join(out, 'views.json'), 'w'), indent=0)
    # back up what ezQuake may write
    bak = os.path.join(ROOT, 'work', 'quake', 'ez_backup')
    os.makedirs(bak, exist_ok=True)
    keep = [os.path.join(qroot, 'ezquake', 'configs', 'config.cfg'), os.path.join(qroot, 'ezquake', '.ezquake_history')]
    for f in keep:
        if os.path.exists(f):
            shutil.copy2(f, os.path.join(bak, os.path.basename(f)))
    shots_dir = os.path.join(qw, 'matchinfo', 'screenshots')
    before = set(glob.glob(os.path.join(shots_dir, '*.*')))
    w = ';'.join(['wait'] * 30)
    lines = [w] * 6 + ['cl_hud 0', 'scr_newhud 0', 'crosshair 0', 'r_drawviewmodel 0', 'con_notifylines 0',
                       'show_fps 0', 'scr_clock 0', 'cl_maxfps 60', 'cam_lockpos 1', w, w]
    # each view is held about 2 s (cl_maxfps 60) and announced in the console log; the window is captured from the
    # screen at the announcement (ezQuake's own screenshot command writes black images here)
    for k, (o, yaw, _) in enumerate(views):
        lines += ['cam_pos_x %g' % o[0], 'cam_pos_y %g' % o[1], 'cam_pos_z %g' % o[2], 'cam_angles_pitch 0',
                  'cam_angles_yaw %g' % yaw, 'cam_angles_roll 0', w, w, 'echo MFVIEW_%d' % k, w, 'screenshot', w, w, w]
    lines += [w, 'echo MFVIEW_END', w, 'quit']
    cfgs = [os.path.join(qw, 'mf_v.cfg'), os.path.join(qw, 'mfgo.cfg')]
    open(cfgs[0], 'w').write('\n'.join(lines) + '\n')
    open(cfgs[1], 'w').write('alias f_demostart "exec mf_v.cfg"\nplaydemo %s\n' % a.demo)
    exe = os.path.join(qroot, 'ezquake.exe')
    LOGS_BEFORE.update(f for f in (os.path.join(qw, 'qconsole.log'), os.path.join(qroot, 'qconsole.log')) if os.path.exists(f))
    try:
        p = subprocess.Popen([exe, '+set', 'vid_fullscreen', '1', '+set', 'vid_minimize_on_focus_loss', '0', '+set', 'sys_inactivesleep', '0', '-condebug',
                              '+exec', 'mfgo.cfg'], cwd=qroot)
        r = subprocess.run(['powershell', '-NoProfile', '-Command', FRONT_PS % p.pid], capture_output=True, text=True)
        print('ezQuake window:', r.stdout.strip() or r.stderr.strip()[:200])
        grab_views(p, qroot, len(views), out)
    finally:
        new = sorted([f for f in glob.glob(os.path.join(shots_dir, '*.*')) if f not in before], key=os.path.getmtime)
        for i, f in enumerate(new, 1):
            shutil.move(f, os.path.join(out, 'ezs_%02d%s' % (i, os.path.splitext(f)[1])))
        for f in (os.path.join(qw, 'qconsole.log'), os.path.join(qroot, 'qconsole.log')):
            if f not in LOGS_BEFORE and os.path.exists(f):
                os.remove(f)
        for f in cfgs:
            if os.path.exists(f):
                os.remove(f)
        for f in keep:
            b = os.path.join(bak, os.path.basename(f))
            if os.path.exists(b):
                shutil.copy2(b, f)
    from PIL import Image
    for pat in ('ez_*.*', 'ezs_*.*'):
        got = sorted(glob.glob(os.path.join(out, pat)))
        dark = sum(1 for f in got if Image.open(f).convert('L').getextrema()[1] < 10)
        print('%s: %d views, %d images, %d black' % (pat, len(views), len(got), dark))


if __name__ == '__main__':
    main()
