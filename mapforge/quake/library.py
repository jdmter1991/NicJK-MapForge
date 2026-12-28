"""Read-only edition-aware local content index. No game VM or native library is loaded.

python -m mapforge.quake.library ROOT OUTPUT
The index contains local file names, hashes, entity data and test states. Keep it private.
"""
import argparse
import collections
import csv
import hashlib
import json
import os
from pathlib import Path
import re
import struct
import tempfile

from . import inventory
from .bsp import parse_entities
from .pak import Source, GameFS

SCHEMA = 1
GAMES = ('id1', 'hipnotic', 'rogue', 'dopa', 'mg1', 'mg3')
SAFE = re.compile(r'[a-z0-9_][a-z0-9_+-]{0,39}\Z')
AUDIO = ('.ogg', '.mp3', '.flac', '.wav')
LOGIC = ('progs.dat', 'qwprogs.dat', 'spprogs.dat', 'csprogs.dat', 'qwprogs.qvm')
TYPES = ('.mdl', '.md5mesh', '.md5anim', '.spr', '.lmp', '.bsp', '.map', '.lit', '.lux',
         '.ent', '.vis', '.nav', '.way', '.bot', '.tga', '.png', '.jpg', '.jpeg', '.dds',
         '.wad', '.pcx', '.txt', '.md', '.json', '.fgd', '.qc', '.qvm', '.dat') + AUDIO


def sha(data):
    return hashlib.sha256(data).hexdigest()


def write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=path.parent, delete=False) as f:
        json.dump(data, f, ensure_ascii=True, indent=1, sort_keys=True, allow_nan=False)
    os.replace(f.name, path)


def sources(folder, diagnostics):
    """Mount only numbered PACKs automatically. Inventory non-standard archives separately."""
    if not folder.is_dir():
        return []
    archives = sorted((p for p in folder.iterdir() if p.is_file() and not p.is_symlink()
                       and p.suffix.lower() in ('.pak', '.pk3', '.kpf', '.zip')),
                      key=lambda p: p.name.lower())
    numbered = sorted((p for p in archives if re.fullmatch('pak[0-9]+', p.stem.lower())
                       and p.suffix.lower() == '.pak'), key=lambda p: int(p.stem[3:]))
    other = [p for p in archives if p.suffix.lower() in ('.pk3', '.kpf')]
    result = []
    for p in numbered + other + [folder]:
        try:
            result.append(Source(str(p)))
        except (ValueError, OSError, struct.error) as error:
            diagnostics.append({'source': p.name, 'error': str(error)})
    for p in archives:
        if p not in numbered + other:
            try:
                raw = Source(str(p))
                diagnostics.append({'unmounted': p.name, 'entries': sorted(raw.names()),
                                    'reason': 'requires explicit profile search order'})
            except Exception as error:
                diagnostics.append({'source': p.name, 'error': str(error)})
    return result


def inspect_program(data):
    """Quake v6 on-disk tables. Retain the program identity even when incompatible."""
    v, crc, st, ns, gd, ngd, fd, nfd, fn, nf, ss, sz, gl, ng, fields = struct.unpack_from('<15i', data)
    if v != 6 or crc != 5927:
        raise ValueError(f'unsupported game logic ABI {v}/{crc}')
    for offset, count, stride in ((st, ns, 8), (gd, ngd, 8), (fd, nfd, 8), (fn, nf, 36),
                                  (ss, sz, 1), (gl, ng, 4)):
        if min(offset, count) < 0 or offset + count * stride > len(data):
            raise ValueError('invalid program table')
    if not (1 <= nf <= 65536 and 1 <= ns <= 1048576 and 1 <= fields <= 4096 and
            92 <= ng <= 65536 and 1 <= sz <= 16777216):
        raise ValueError('program exceeds VM limits')
    names, bindings = set(), {}
    for j in range(1, nf):
        first, _, _, _, name = struct.unpack_from('<5i', data, fn + 36 * j)
        end = data.find(b'\0', ss + name, ss + sz)
        if not (0 <= name < sz and end >= 0 and first < ns):
            raise ValueError('invalid program function')
        name = data[ss + name:end].decode('latin1')
        if first > 0:
            names.add(name)
        elif name:
            bindings[name] = -first if first else 'by name'
    return ({'version': v, 'crc': crc, 'sha256': sha(data), 'bindings': bindings,
             'globals': ng, 'fields': fields, 'statements': ns, 'functions': nf}, names)


def track_table(fs):
    table = {}
    for source in fs.sources:
        for name in sorted(source.names()):
            match = re.fullmatch(r'music/track([0-9]{1,3})(\.[a-z0-9]+)', name)
            if not match:
                continue
            number, ext = str(int(match[1])), match[2]
            if number not in table or ext in AUDIO:
                table[number] = {'name': name, 'status': 'available' if ext in AUDIO else 'unsupported',
                                 'container': Path(source.path).name}
    return table


def map_info(data, name, functions, tracks, campaign, override=None):
    if len(data) < 124 or data[:4] not in (b'BSP2', b'2PSB', b'\x1d\0\0\0'):
        raise ValueError('unsupported or truncated map header')
    lumps = list(struct.iter_unpack('<ii', data[4:124]))
    if any(o < 0 or n < 0 or o + n > len(data) for o, n in lumps):
        raise ValueError('bad lump offset')
    o, n = lumps[0]
    raw = override if override is not None else data[o:o+n]
    if len(raw) > 16 * 1024 * 1024:
        raise ValueError('oversized entity list')
    entities = parse_entities(raw.split(b'\0')[0].decode('latin1'))
    if not entities or entities[0].get('classname') != 'worldspawn':
        raise ValueError('no worldspawn')
    count = collections.Counter(e.get('classname', '') for e in entities)
    world = entities[0]
    targets = collections.defaultdict(list)
    for i, e in enumerate(entities):
        if e.get('targetname'):
            targets[e['targetname']].append(i)
    exits, missing, classes = [], [], {}
    for i, e in enumerate(entities):
        cname = e.get('classname', '')
        if cname not in classes:
            classes[cname] = {'count': count[cname], 'handler': 'QuakeC' if cname in functions else 'unresolved',
                              'test': 'not run', 'links': []}
        if 'map' in e or cname == 'trigger_changelevel':
            exits.append({'id': i, 'to': e.get('map', '').lower(), 'class': cname,
                          'flags': e.get('spawnflags', '0'), 'target': e.get('target', '')})
        for field in ('target', 'killtarget'):
            if e.get(field):
                link = {'id': i, 'key': field, 'name': e[field], 'destinations': targets.get(e[field], [])}
                classes[cname]['links'].append(link)
                if not link['destinations']:
                    missing.append(link)
    raw_track = world.get('sounds', '0')
    track = str(int(raw_track)) if re.fullmatch(r'[0-9]{1,3}', raw_track) else 'unknown'
    music = tracks.get(track, {'status': 'silent' if track == '0' else 'unavailable'})
    info = {'name': name, 'type': inventory.classify(name, entities, campaign),
            'format': inventory.bsp_version(data), 'title': world.get('message', name),
            'music': dict(music, number=track), 'sha256': sha(data), 'entity_sha256': sha(raw),
            'count': len(entities), 'submodels': lumps[14][1] // 64, 'exits': exits,
            'starts': {k: v for k, v in count.items() if k.startswith('info_player_')},
            'unresolved': sorted(set(classes) - functions), 'missing_links': len(missing)}
    return info, {'classes': classes, 'entities': entities, 'unresolved_references': missing}


def profile(root, edition, game, mounted=None):
    base = Path(root) / ('rerelease' if edition == 'rerelease' else '')
    if edition not in ('original', 'rerelease') or not SAFE.fullmatch(game):
        raise ValueError('invalid edition or game')
    layers, issues = [], []
    for key in (['id1'] if game == 'id1' else ['id1', game]):
        folder = next((p for p in base.iterdir() if p.name.lower() == key and p.is_dir()), None)
        if not folder or folder.is_symlink():
            issues.append({'missing': key})
            continue
        if mounted is not None:
            if folder not in mounted:
                mounted[folder] = sources(folder, issues)
            layers += mounted[folder]
        else:
            layers += sources(folder, issues)
    return GameFS(layers), issues


def scan(root, destination):
    root, destination = Path(root).resolve(), Path(destination).resolve()
    if not root.is_dir() or root in (destination, *destination.parents):
        raise ValueError('use a separate output directory outside the game installation')
    index = {'schema': SCHEMA, 'profiles': {}, 'auxiliary': [], 'root': str(root)}
    mounted, matrix = {}, []
    for edition, base in (('original', root), ('rerelease', root / 'rerelease')):
        if not base.is_dir():
            continue
        for archive in base.glob('*.kpf'):
            try:
                index['auxiliary'].append({'path': str(archive.relative_to(root)), 'entries': sorted(Source(str(archive)).names())})
            except Exception as ex:
                index['auxiliary'].append({'path': archive.name, 'error': str(ex)})
        for folder in sorted(base.iterdir(), key=lambda p: p.name.lower()):
            game = folder.name.lower()
            if not folder.is_dir() or folder.is_symlink() or game == 'rerelease' or not SAFE.fullmatch(game):
                continue
            key = edition + '/' + game
            fs, issues = profile(root, edition, game, mounted)
            own = mounted.get(folder, [])
            files, maps = {}, {}
            camp = inventory.CAMPAIGNS.get(game, ('custom', game, 'q1'))
            for source in own:
                for name in sorted(source.names()):
                    if not name.endswith(TYPES) or name in ('config.cfg', 'autoexec.cfg'):
                        continue
                    try:
                        data = source.read(name)
                        files.setdefault(name, []).append({'container': str(Path(source.path).relative_to(root)),
                                                          'size': len(data), 'sha256': sha(data)})
                    except Exception as exc:
                        issues.append({'name': name, 'error': str(exc)})
            if not files and not issues:
                continue
            print(key, len(files), 'resources', flush=True)
            out = destination / key
            write_json(out / 'resources.json', files)
            tracks = track_table(fs)
            present = sorted(set(files) & set(LOGIC))
            program, functions = {}, set()
            if 'progs.dat' in present:
                try:
                    program, functions = inspect_program(fs.read('progs.dat'))
                except Exception as exc:
                    issues.append({'error': str(exc), 'name': 'progs.dat'})
            for entry in sorted(files):
                if not re.fullmatch(r'maps/[^/]+\.bsp', entry):
                    continue
                name = entry[5:-4]
                try:
                    if not SAFE.fullmatch(name):
                        raise ValueError('needs a portable map alias')
                    ent_file = entry[:-4] + '.ent'
                    ent = fs.read(ent_file) if ent_file in files else None
                    info, entities = map_info(fs.read(entry), name, functions, tracks, camp[0], ent)
                    info['external_entities'] = bool(ent)
                    write_json(out / 'entities' / (name + '.json'), entities)
                except Exception as exc:
                    info = {'error': str(exc), 'name': name, 'type': 'unreadable'}
                maps[name] = info
                for session in ('solo', 'coop', 'competitive'):
                    for rules in ('classic', 'ja', 'hybrid'):
                        matrix.append([key, name, info['type'], session, rules, 1] + [0] * 6)
            graph = {name: m['exits'] for name, m in maps.items() if 'exits' in m}
            missing_exits = sorted({e['to'] for edges in graph.values() for e in edges if e['to'] not in maps})
            p = {'id': key, 'name': camp[1], 'edition': edition, 'game': game, 'campaign': camp[0],
                 'entry': 'start' if 'start' in maps else None, 'logic': present, 'program': program,
                 'search': [str(Path(s.path).relative_to(root)) for s in fs.sources],
                 'dependencies': [] if game == 'id1' else [edition + '/id1'],
                 'resources': len(files), 'tracks': tracks, 'issues': issues,
                 'maps': maps, 'missing_exits': missing_exits, 'state': 'discovered'}
            write_json(out / 'graph.json', graph)
            write_json(out / 'profile.json', p)
            index['profiles'][key] = p
    if not index['profiles']:
        raise ValueError('no local game data found')
    write_json(destination / 'index.json', index)
    # This file is a fresh discovery snapshot. Never overwrite manually recorded evidence.
    with (destination / 'discovery.csv').open('w', encoding='utf-8', newline='') as f:
        writer = csv.writer(f)
        writer.writerow(['profile', 'map', 'kind', 'session', 'rules', 'discovered', 'converted',
                         'built', 'loaded', 'smoke', 'traversed', 'completed'])
        writer.writerows(matrix)
    return index


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root')
    parser.add_argument('destination')
    args = parser.parse_args()
    scan(args.root, args.destination)
