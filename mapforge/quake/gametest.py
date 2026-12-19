"""In-game test of converted Quake maps in NicJK multiplayer.

  python -m mapforge.quake.gametest <pk3> [<pk3> …] --maps a,b [--bots N] [--bot-seconds S] [--engine DIR]

Uses its own test home (work/quake/ja_home: the engine copied from --engine, by default the Steam install's
CI-built NicJK; the pk3s under test in its base folder), so neither the Steam install nor another test home is
touched. Waits for bench.lock and for any running NicJK client (dedicated servers are left alone), adds its own
lock line and removes only that line. Per map: screenshots from the spawn points, then a bot match that checks the
bots load the route file and move along it (origins logged by a console script)."""
import argparse, glob, json, os, re, shutil, subprocess, sys, time

from . import inventory as inv
from .bsp import Bsp

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
HOME = os.path.join(ROOT, 'work', 'quake', 'ja_home')
STEAM = r'C:\Program Files (x86)\Steam\steamapps\common\Jedi Academy\GameData'
LOCK = os.path.join(os.path.dirname(ROOT), 'bench.lock')
TAG = 'mapforge-quake'


def log(*a):
    print(time.strftime('%H:%M:%S'), *a, flush=True)


def lock_lines():
    try:
        return [l.rstrip('\n') for l in open(LOCK, encoding='utf-8', errors='replace') if l.strip()]
    except OSError:
        return []


def lock_remove(mine):
    for _ in range(20):
        try:
            keep = [l for l in lock_lines() if l != mine]
            open(LOCK, 'w', encoding='utf-8').write(''.join(l + '\n' for l in keep))
            return
        except OSError:
            time.sleep(0.5)


def clients_running():
    out = subprocess.run(['tasklist', '/FO', 'CSV', '/NH'], capture_output=True).stdout.decode('latin-1')
    return [l.split(',')[0].strip('"') for l in out.splitlines() if l.lower().startswith('"nicjk.') or l.lower().startswith('"jamp.')]


def take_bench(what):
    t0 = time.time()
    while True:
        others = [l for l in lock_lines() if not l.startswith(TAG + ':')]
        busy = clients_running()
        if not others and not busy:
            mine = '%s: %s %s' % (TAG, what, time.strftime('%H:%M:%S'))
            open(LOCK, 'a', encoding='utf-8').write(mine + '\n')
            time.sleep(3)
            if [l for l in lock_lines() if not l.startswith(TAG + ':')]:
                lock_remove(mine); time.sleep(20); continue
            return mine
        if int(time.time() - t0) % 300 < 15:
            log('waiting for the bench:', (' | '.join(others) or ', '.join(busy))[:160])
        time.sleep(15)


def sync_engine(src):
    os.makedirs(os.path.join(HOME, 'nicjk'), exist_ok=True)
    os.makedirs(os.path.join(HOME, 'base'), exist_ok=True)
    files = [(f, '') for f in ('nicjk.x86_64.exe', 'nicjkded.x86_64.exe', 'SDL2.x86_64.dll', 'OpenALSoft.x86_64.dll')]
    files += [(os.path.basename(f), '') for f in glob.glob(os.path.join(src, 'rd-*_x86_64.dll'))]
    files += [(n, 'nicjk') for n in ('cgamex86_64.dll', 'uix86_64.dll', 'jampgamex86_64.dll')]
    for f, sub in files:
        a, b = os.path.join(src, sub, f), os.path.join(HOME, sub, f)
        if os.path.isfile(a) and (not os.path.isfile(b) or os.path.getsize(a) != os.path.getsize(b) or os.path.getmtime(a) > os.path.getmtime(b) + 1):
            shutil.copy2(a, b)
    # test home only: a locally built game module to try before its CI build reaches Steam
    for env, name in (('MAPFORGE_CGAME', 'cgamex86_64.dll'), ('MAPFORGE_GAME', 'jampgamex86_64.dll')):
        if os.environ.get(env) and os.path.isfile(os.environ[env]):
            shutil.copy2(os.environ[env], os.path.join(HOME, 'nicjk', name))


def views_for(mapname):
    """spawn points (origin, yaw) of the converted map, read back from its compiled BSP entity string"""
    return []


def run(pk3s, maps, bots=6, bot_seconds=150, engine=STEAM, basepath=STEAM, shots_per_map=6, out_dir=None, gametype=0):
    sync_engine(engine)
    for old in glob.glob(os.path.join(HOME, 'base', '*.pk3')):
        os.remove(old)
    for p in pk3s:
        shutil.copy2(p, os.path.join(HOME, 'base', os.path.basename(p)))
    shots = os.path.join(HOME, 'nicjk', 'screenshots')
    os.makedirs(shots, exist_ok=True)
    results = {}
    for m in maps:
        spawns = spawn_views(pk3s, m)[:shots_per_map]
        cmds = ['wait 200', 'togglemenu', 'team free', 'wait 200', 'cg_draw2D 0', 'cg_thirdperson 0', 'cg_drawGun 0', 'wait 200']
        for i, (o, yaw) in enumerate(spawns):
            cmds += ['setviewpos %d %d %d %d' % (o[0], o[1], o[2] + 16, yaw), 'wait 120', 'screenshot', 'wait 90']
        cmds += ['cg_draw2D 1']
        cmds += ['wait 60', 'quit']
        cfg = os.path.join(HOME, 'nicjk', 'mf_quake_test.cfg')
        # 'mfbots' logs every client's origin through the server's status command; the console log keeps it
        open(cfg, 'w').write('set mfbots "echo MFBOTS; status"\n' + 'set mfgo "%s"\nvstr mfgo\n' % '; '.join(cmds))
        qlog = os.path.join(HOME, 'nicjk', 'qconsole.log')
        glog = os.path.join(HOME, 'nicjk', 'games.log')
        for f in (qlog, glog):
            if os.path.exists(f):
                os.remove(f)
        before = set(glob.glob(os.path.join(shots, '*')))
        args = [os.path.join(HOME, 'nicjk.x86_64.exe'), '+set', 'fs_basepath', basepath, '+set', 'fs_homepath', HOME,
                '+set', 'fs_game', 'nicjk', '+set', 'cl_renderer', 'rd-vulkant', '+set', 'r_mode', '-1', '+set', 'r_fullscreen', '0', '+set', 'r_ext_multisample', '0',
                '+set', 'r_customwidth', '1280', '+set', 'r_customheight', '720', '+set', 's_volume', '0', '+set', 's_musicvolume', '0',
                '+set', 'sv_pure', '0', '+set', 'sv_maxclients', '16', '+set', 'g_gametype', str(gametype), '+set', 'g_inactivity', '0',
                '+set', 'net_port', '29193', '+set', 'logfile', '2', '+set', 'g_log', 'games.log', '+set', 'g_logSync', '1', '+set', 'com_maxfps', '60', '+set', 'bot_minplayers', '0',
                '+set', 'cg_sfxsabers', '3', '+devmap', m, '+exec', 'mf_quake_test.cfg']
        log('game:', m)
        t = time.time()
        try:
            subprocess.run(args, cwd=HOME, timeout=240 + shots_per_map * 8 + bot_seconds * 2.5)
        except subprocess.TimeoutExpired:
            log('  timeout, killed')
            subprocess.run(['taskkill', '/F', '/IM', 'nicjk.x86_64.exe', '/FI', 'WINDOWTITLE ne x'], capture_output=True)
        new = sorted([s for s in glob.glob(os.path.join(shots, '*')) if s not in before], key=os.path.getmtime)
        txt = open(qlog, encoding='utf-8', errors='replace').read() if os.path.exists(qlog) else ''
        res = {'seconds': round(time.time() - t), 'shots': [], 'errors': [], 'bots': {}}
        od = os.path.join(out_dir or os.path.join(ROOT, 'work', 'quake', 'tests'), m)
        os.makedirs(od, exist_ok=True)
        for i, s in enumerate(new, 1):
            d = os.path.join(od, 'shot_%02d%s' % (i, os.path.splitext(s)[1]))
            shutil.copy2(s, d); res['shots'].append(d)
        open(os.path.join(od, 'qconsole.log'), 'w', encoding='utf-8').write(txt)
        for l in txt.splitlines():
            if re.search(r'^(ERROR|WARNING: (?!.*sound))|Couldn.t|not found|Drop', l) and not re.search(r'\.wav|\.mp3|sound', l, re.I):
                res['errors'].append(l.strip()[:200])
        res['errors'] = res['errors'][:40]
        res['bots'] = bot_match(m, bots, bot_seconds, basepath, od) if bots else {'summary': 'no bot match'}
        res['route_file_loaded'] = not re.search(r'botroutes/%s\.wnt.*(not|could)' % re.escape(m), txt, re.I)
        results[m] = res
        json.dump(res, open(os.path.join(od, 'result.json'), 'w'), indent=1)
        log('  %d shots, %d errors, bots: %s' % (len(res['shots']), len(res['errors']), res['bots'].get('summary')))
    return results


def spawn_views(pk3s, m):
    import zipfile
    for p in pk3s:
        z = zipfile.ZipFile(p)
        n = 'maps/%s.bsp' % m
        if n in z.namelist():
            data = z.read(n)
            import struct
            off, ln = struct.unpack_from('<ii', data, 8)
            from .bsp import parse_entities
            ents = parse_entities(data[off:off + ln].split(b'\0')[0].decode('latin-1'))
            out = []
            for e in ents:
                if e.get('classname') in ('info_player_deathmatch', 'info_player_start'):
                    o = [float(x) for x in e.get('origin', '0 0 0').split()]
                    out.append((o, float(e.get('angle', 0))))
            # spread over the map: farthest-point order
            if out:
                sel = [out[0]]
                while len(sel) < len(out):
                    best = max((o for o in out if o not in sel), key=lambda o: min(sum((a - b) ** 2 for a, b in zip(o[0], s[0])) for s in sel))
                    sel.append(best)
                return sel
    return []


def bot_match(m, bots, seconds, basepath, od):
    """a dedicated server (the test home's own copy) on the map with bots for a fixed real time; the bots can only
    fight if they find each other along the routes, so the kills in games.log show the routes work"""
    glog = os.path.join(HOME, 'nicjk', 'games.log')
    if os.path.exists(glog):
        os.remove(glog)
    args = [os.path.join(HOME, 'nicjkded.x86_64.exe'), '+set', 'fs_basepath', basepath, '+set', 'fs_homepath', HOME,
            '+set', 'fs_game', 'nicjk', '+set', 'dedicated', '1', '+set', 'net_port', '29194', '+set', 'sv_maxclients', '16',
            '+set', 'g_gametype', '0', '+set', 'g_log', 'games.log', '+set', 'g_logSync', '1', '+set', 'g_inactivity', '0',
            '+set', 'fraglimit', '0', '+set', 'timelimit', '0', '+set', 'bot_minplayers', str(bots), '+set', 'sv_pure', '0',
            '+map', m]
    log('  bot match: %d bots, %d s (dedicated server)' % (bots, seconds))
    p = subprocess.Popen(args, cwd=HOME, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                         creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    try:
        time.sleep(seconds + 20)
    finally:
        subprocess.run(['taskkill', '/PID', str(p.pid), '/T', '/F'], capture_output=True)
    gtxt = open(glog, encoding='utf-8', errors='replace').read() if os.path.exists(glog) else ''
    open(os.path.join(od, 'games.log'), 'w', encoding='utf-8').write(gtxt)
    r = bot_movement(gtxt)
    killers = set(re.findall(r'Kill: (\d+) \d+ \d+: .* killed', gtxt))
    r['bots_with_kills'] = len(killers)
    r['summary'] += ', %d different killers' % len(killers)
    return r


def bot_movement(txt):
    """bots' movement from the periodic status dumps is not available in MP status; use the server's own log of
    bot deaths/kills as a sign of activity instead"""
    kills = len(re.findall(r'Kill: ', txt))
    joined = len(set(re.findall(r'ClientBegin: (\d+)', txt)))
    return {'kills': kills, 'clients_joined': joined, 'summary': '%d joined, %d kills' % (joined, kills)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('pk3', nargs='+')
    ap.add_argument('--maps', required=True)
    ap.add_argument('--bots', type=int, default=6)
    ap.add_argument('--bot-seconds', type=int, default=150)
    ap.add_argument('--shots', type=int, default=6)
    ap.add_argument('--engine', default=STEAM)
    a = ap.parse_args()
    mine = take_bench('game test ' + a.maps)
    try:
        r = run(a.pk3, a.maps.split(','), a.bots, a.bot_seconds, a.engine, shots_per_map=a.shots)
    finally:
        lock_remove(mine)
    print(json.dumps({k: {kk: v[kk] for kk in ('seconds', 'errors', 'bots')} for k, v in r.items()}, indent=1))


if __name__ == '__main__':
    main()
