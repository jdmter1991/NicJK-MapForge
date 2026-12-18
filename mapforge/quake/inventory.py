"""Persistent inventory of every Quake 1 map MapForge can see: the Steam Quake install (original and rerelease
folders, expansions, mods, multiplayer packs) plus any folder or archive registered later.

  python -m mapforge.quake.inventory scan [quake_root]       rescans, keeps every map's conversion status
  python -m mapforge.quake.inventory add <path>               registers another .bsp / .pak / .pk3 / folder
  python -m mapforge.quake.inventory list [campaign]

The inventory lives in work/quake/inventory.json. The Quake install is only read."""
import json, os, struct, sys, time

from .pak import Source, game_sources
from .bsp import Bsp

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DB = os.path.join(ROOT, 'work', 'quake', 'inventory.json')
DEFAULT_ROOT = r'B:\SteamLibrary\steamapps\common\Quake'

# game folder → campaign id, display name, JA name prefix
CAMPAIGNS = {
    'id1': ('base', 'Quake (original campaign)', 'q1_base'),
    'hipnotic': ('hipnotic', 'Scourge of Armagon', 'q1_hipnotic'),
    'rogue': ('rogue', 'Dissolution of Eternity', 'q1_rogue'),
    'dopa': ('dotp', 'Dimension of the Past', 'q1_dotp'),
    'mg1': ('dotm', 'Dimension of the Machine', 'q1_dotm'),
    'mg3': ('dawn', 'Dawn of the Machine', 'q1_dawn'),
    'ctf': ('ctf', 'Quake CTF', 'q1_ctf'),
    'arena': ('arena', 'Rocket Arena', 'q1_arena'),
    'fortress': ('fortress', 'Team Fortress maps', 'q1_tf'),
    'prox': ('prox', 'Prox maps', 'q1_prox'),
    'qw': ('qw', 'QuakeWorld / nQuake multiplayer maps', 'q1'),
}
CUSTOM_NAMES = {'ninpib': 'ninpib'}      # custom maps that keep their own name


def bsp_version(head):
    if head[:4] in (b'BSP2', b'2PSB'):
        return head[:4].decode()
    v = struct.unpack('<i', head[:4])[0]
    return {29: 'BSP29', 30: 'BSP30 (Half-Life)', 38: 'IBSP38 (Quake 2)'}.get(v, 'unknown %r' % head[:4])


def classify(name, ents, campaign):
    cls = [e.get('classname', '').lower() for e in ents]
    mon = sum(1 for c in cls if c.startswith('monster_'))
    dm = sum(1 for c in cls if c == 'info_player_deathmatch')
    ctf = sum(1 for c in cls if c in ('info_player_team1', 'info_player_team2', 'item_flag_team1', 'item_flag_team2'))
    n = name.lower()
    if n.startswith('b_'):
        return 'bmodel'
    if n.startswith('test_') or n in ('mals_combatbox',):
        return 'test'
    if campaign == 'ctf' or n.startswith('ctf') or (ctf and mon == 0):
        return 'ctf'
    if n.startswith('horde'):
        return 'horde'
    if campaign in ('arena', 'fortress', 'qw', 'prox'):
        return 'mp'
    if n.startswith(('dm', 'hipdm', 'mgdm', 'e5dm')) or (mon == 0 and dm >= 2):
        return 'dm'
    if mon > 0 or 'trigger_changelevel' in cls:
        return 'sp'
    return 'other'


def _scan_container(src, game, variant, root):
    out = []
    for n in sorted(src.names()):
        if not (n.endswith('.bsp') and n.startswith('maps/')) or n.count('/') != 1:
            continue
        data = src.read(n)
        rec = {'map': os.path.basename(n)[:-4], 'entry': n, 'container': os.path.relpath(src.path, root) if src.path.startswith(root) else src.path,
               'container_kind': src.kind, 'game': game, 'variant': variant, 'bytes': len(data),
               'format': bsp_version(data[:4])}
        try:
            b = Bsp(data, rec['map'])
            rec['entities'] = len(b.entities)
            rec['textures'] = len(b.textures)
            rec['message'] = (b.entities[0].get('message', '') if b.entities else '').replace('\n', ' ').strip()
            rec['monsters'] = sum(1 for e in b.entities if e.get('classname', '').startswith('monster_'))
            rec['dm_spawns'] = sum(1 for e in b.entities if e.get('classname') == 'info_player_deathmatch')
            ents = b.entities
        except Exception as ex:
            rec['error'] = str(ex)
            ents = []
        out.append((rec, ents))
    return out


def scan(root=DEFAULT_ROOT):
    old = load() if os.path.exists(DB) else {'maps': {}}
    maps = {}
    t = time.time()
    containers = []
    for sub, variant in (('', 'original'), ('rerelease', 'rerelease')):
        base = os.path.join(root, sub) if sub else root
        if not os.path.isdir(base):
            continue
        for game in sorted(os.listdir(base)):
            gdir = os.path.join(base, game)
            if not os.path.isdir(gdir) or game.lower() == 'rerelease':
                continue
            for s in game_sources(gdir):
                containers.append((s, game.lower(), variant))
    for c in old.get('extra_sources', []):
        try:
            containers.append((Source(c), 'custom', 'custom'))
        except Exception:
            pass
    for src, game, variant in containers:
        for rec, ents in _scan_container(src, game, variant, root):
            camp = CAMPAIGNS.get(game, ('custom', 'Custom imported maps', 'q1'))
            rec['campaign'] = camp[0]
            rec['campaign_name'] = camp[1]
            rec['type'] = classify(rec['map'], ents, camp[0])
            if rec['map'] in CUSTOM_NAMES:
                rec['campaign'] = 'custom'; rec['campaign_name'] = 'Custom imported maps'
                rec['ja_name'] = CUSTOM_NAMES[rec['map']]
            elif camp[2] == 'q1':
                rec['ja_name'] = 'q1_' + rec['map']
            else:
                rec['ja_name'] = camp[2] + '_' + rec['map']
            key = '%s/%s/%s' % (variant, game, rec['map'])
            if key in maps:          # the same map again later in the search path (pak1 over pak0, loose over pak)
                rec['overrides'] = maps[key]['container']
            prev = old['maps'].get(key, {})
            for k in ('status', 'builds', 'notes'):
                if k in prev:
                    rec[k] = prev[k]
            rec.setdefault('status', {'converted': {}, 'compiled': {}, 'gameplay': 'not started', 'bot_routes': 'n/a' if rec['type'] not in ('dm', 'mp', 'ctf') else 'not started'})
            maps[key] = rec
    # the original and rerelease copies of one map: the rerelease one is the default build source
    for key, rec in maps.items():
        v, g, m = key.split('/')
        if v == 'original' and ('rerelease/%s/%s' % (g, m)) in maps:
            rec['superseded_by'] = 'rerelease/%s/%s' % (g, m)
    db = {'quake_root': root, 'scanned': time.strftime('%Y-%m-%d %H:%M:%S'), 'seconds': round(time.time() - t, 1),
          'extra_sources': old.get('extra_sources', []), 'maps': maps}
    save(db)
    return db


def load():
    return json.load(open(DB, encoding='utf-8'))


def save(db):
    os.makedirs(os.path.dirname(DB), exist_ok=True)
    tmp = DB + '.tmp'
    json.dump(db, open(tmp, 'w', encoding='utf-8'), indent=1)
    os.replace(tmp, DB)


def save_item(key, it):
    """write one map's record back (status after a build), re-reading the file so other builds are kept"""
    db = load()
    db['maps'][key] = it
    save(db)


def sources_for(root, it):
    """search path for a map: id1 data first (palette, sounds), then its own game folder"""
    base = os.path.join(root, 'rerelease') if it['variant'] == 'rerelease' else root
    srcs = game_sources(os.path.join(root, 'id1'))
    if it['variant'] == 'rerelease':
        srcs += game_sources(os.path.join(base, 'id1'))
    if it['game'] not in ('id1', 'custom'):
        srcs += game_sources(os.path.join(base, it['game']))
    return srcs


def read_map(root, it):
    c = it['container']
    path = c if os.path.isabs(c) else os.path.join(root, c)
    return Source(path).read(it['entry'])


def hd_sources(root):
    out = []
    for p in ('qw/textures.pk3', 'qw/nquake.pk3'):
        fp = os.path.join(root, p)
        if os.path.exists(fp):
            out.append(Source(fp))
    d = os.path.join(root, 'qw')
    if os.path.isdir(os.path.join(d, 'textures')):
        s = Source.__new__(Source)
        s.path = d; s.kind = 'dir'; s.entries = {}
        for r, _, fs in os.walk(os.path.join(d, 'textures')):
            for f in fs:
                full = os.path.join(r, f)
                s.entries[os.path.relpath(full, d).replace('\\', '/').lower()] = full
        out.append(s)
    return out


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else 'list'
    if cmd == 'scan':
        db = scan(sys.argv[2] if len(sys.argv) > 2 else DEFAULT_ROOT)
        print('%d maps in %.1fs' % (len(db['maps']), db['seconds']))
    elif cmd == 'add':
        db = load()
        db.setdefault('extra_sources', []).append(os.path.abspath(sys.argv[2]))
        save(db)
        db = scan(db['quake_root'])
        print('%d maps' % len(db['maps']))
    else:
        db = load()
        for k, r in sorted(db['maps'].items()):
            if len(sys.argv) > 2 and r['campaign'] != sys.argv[2]:
                continue
            print('%-40s %-8s %-10s %-28s %s' % (k, r['type'], r['format'], r['ja_name'], r.get('message', '')[:40]))


if __name__ == '__main__':
    main()
