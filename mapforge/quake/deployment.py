"""Verify and install generated local content for one edition in an isolated game folder.

Example: python -m mapforge.quake.deployment INDEX PRIVATE_DIR GameData/nicjk
         --profile original/id1 --music
Does not copy host configuration, saves, other people's game files or executables.
"""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import zipfile

from . import library, private
from .pak import canonical


def metadata(path):
    if not path.is_file():
        raise ValueError(f'not built: {path.name}')
    return json.loads(path.read_bytes())


def package(root, name, data):
    path=root/'pk3'/('q1priv_'+name+'.pk3')
    if not path.is_file() or data.get('package_hash') != private.file_hash(path):
        raise ValueError('rebuild missing or modified '+path.name)
    return path


def verify(index, root, profile, scale='source', maps=(), navigation=True):
    """Match packages to the currently scanned campaign, not just the map names."""
    p=index['profiles'][profile]
    group=private.tag(p['edition'], p['game'], scale)
    expected=private.identity(p,scale)
    logic=p['program'].get('sha256','')
    parts=[]
    playable={}
    tracks=set()
    if logic:
        bank=metadata(root/'reports'/(group+'-bank.json'))
        if bank['program_hash']!=logic:
            raise ValueError('stale program for '+group)
        path=package(root,'bank_'+group,bank)
        with zipfile.ZipFile(path) as z:
            if library.sha(z.read('q1data/'+group+'.qvm6'))!=logic:
                raise ValueError('program mismatch for '+group)
        parts.append(path)
    selected=sorted(set(maps) if maps else (k for k,m in p['maps'].items()
                       if m['type'] not in ('unreadable','bmodel','test')))
    if not selected:
        raise ValueError('no eligible maps for '+profile)
    for name in selected:
        label=private.alias(group,name)
        entry=p['maps'].get(name)
        if not entry or entry['type'] in ('unreadable','bmodel','test'):
            raise ValueError('not an installed playable map: '+label)
        report=metadata(root/'reports'/(label+'.json'))
        actual=report['settings']
        digest=private.cache_id([private.FORMAT,expected,name,entry['sha256'],
                                 entry['entity_sha256'],private.SCALES[scale]])
        if (actual['id']!=expected or actual['logic']!=logic or report['alias']!=label
            or report['gameplay_hash']!=digest):
            raise ValueError('rescan/rebuild mismatched campaign or map: '+label)
        path=package(root,label,report)
        with zipfile.ZipFile(path) as z:
            fields=z.read('q1data/'+label+'.qmf').decode('ascii').split()
            if fields!=['Q1M'+str(private.FORMAT),group,name,f'{private.SCALES[scale]:.5f}',
                        digest,expected,str(int(bool(logic)))]:
                raise ValueError('manifest mismatch for '+label)
        valid=metadata(root/'validation'/(label+'.json'))
        if not (valid['passed'] and valid['package_hash']==report['package_hash']
                and valid['compiled_sha256']==report['map_hash']):
            raise ValueError('run geometry validation again for '+label)
        parts.append(path)
        if navigation:
            nav=metadata(root/'navigation'/(label+'.json'))
            if nav['compiled']!=report['map_hash'] or nav['scale']!=private.SCALES[scale]:
                raise ValueError('rebuild stale navigation for '+label)
            parts.append(package(root,'nav_'+label,nav))
        playable[label]=digest
        track=str(report.get('music',{}).get('number',''))
        if track.isdigit() and 2<=int(track)<=255:
            tracks.add(int(track))
    return {'campaign':expected,'group':group,'maps':playable,'program':logic,
            'navigation':navigation,'tracks':sorted(tracks)},parts


def combine(parts,dest):
    """Keep package counts and file opens low. Only accept generated data types."""
    seen=set()
    allowed={'.shader','.arena','.tga','.png','.jpg','.md3','.wav','.bsp','.bspq','.entq',
             '.qbc','.qma','.qloc','.qvm6','.qmf','.qng'}
    with zipfile.ZipFile(dest,'w',allowZip64=False) as out:
        for part in parts:
            with zipfile.ZipFile(part) as pack:
                for member in sorted(pack.infolist(),key=lambda m:m.filename):
                    name=canonical(member.filename)
                    if (name!=member.filename or name in seen or Path(name).suffix not in allowed
                        or not name.startswith(('maps/','q1data/','textures/','shaders/','scripts/',
                                                'models/q1/','sound/q1/','gfx/q1/','levelshots/'))):
                        raise ValueError('unexpected or duplicate generated entry: '+name)
                    seen.add(name)
                    info=zipfile.ZipInfo(name,(1980,1,1,0,0,0))
                    info.external_attr=0o600<<16
                    info.compress_type=zipfile.ZIP_DEFLATED
                    info.file_size=member.file_size
                    with pack.open(member) as f, out.open(info,'w') as to:
                        shutil.copyfileobj(f,to,256*1024)
    with zipfile.ZipFile(dest) as z:
        if z.testzip():
            raise ValueError('generated campaign failed CRC verification')
    return len(seen)

def install(index, root, target, profile, scale='source', maps=(), music=False, navigation=True, check=False):
    index=metadata(Path(index))
    root=private.paths(index,root,target)
    target=Path(target).resolve()
    data,parts=verify(index,root,profile,scale,maps,navigation)
    group=data['group']
    data['profile']=profile
    data['parts']=len(parts)
    data['scale']=scale
    data['available_tracks']=[]
    data['missing_tracks']=[]
    for track in data['tracks']:
        audio=root/'audio'/group/f'track{track:02d}.mp3'
        data['available_tracks' if audio.is_file() else 'missing_tracks'].append(track)
    data['source_id']=private.cache_id([(p.name,private.file_hash(p)) for p in parts])
    if check:
        return data
    # Don't allow a previous loose build to shadow this snapshot in the VFS.
    existing={p.name for p in target.glob('q1priv_*.pk3')}
    conflicts=sorted({p.name for p in parts}&existing)
    if conflicts:
        raise ValueError(f"{len(conflicts)} separate packages overlap. Use a fresh game folder, first conflict {conflicts[0]}")
    if target==root or root in target.parents or target in root.parents:
        raise ValueError('keep the conversion cache outside the game folder')
    target.mkdir(exist_ok=True,parents=True)
    name='q1priv_campaign_'+group
    dest=target/(name+'.pk3')
    record=root/'deployments'/(name+'.json')
    old=metadata(record) if record.is_file() else {}
    if dest.exists() and old.get('source_id')==data['source_id'] and old.get('package_hash')==private.file_hash(dest):
        data.update(entries=old['entries'],package_hash=old['package_hash'],status='cached')
    else:
        if dest.exists() and not maps and not zipfile.is_zipfile(dest):
            raise ValueError('unknown existing file '+dest.name)
        if dest.exists() and maps:
            with zipfile.ZipFile(dest) as z:
                previous={Path(x).stem for x in z.namelist() if x.endswith('.qmf')}
                if previous-set(data['maps']):
                    raise ValueError('a subset cannot replace a larger installed profile, use a fresh folder')
        with tempfile.TemporaryDirectory(dir=root/'work',prefix='install-') as tmp:
            archive=Path(tmp)/dest.name
            data['entries']=combine(parts,archive)
            data['package_hash']=private.file_hash(archive)
            private.deploy(archive,target,data['package_hash'])
            data['status']='installed'
    if music:
        # Loose client-only files. Never place music inside a PK3.
        local=target/'music'/'q1'/group
        if not local.resolve().is_relative_to(target):
            raise ValueError('music folder outside the private profile')
        local.mkdir(parents=True,exist_ok=True)
        for src in sorted((root/'audio'/group).glob('track*.mp3')):
            if not re.fullmatch(r'track[0-9]{2,3}\.mp3',src.name) or src.is_symlink():
                continue
            dst=local/src.name
            key=private.file_hash(src)
            if dst.is_file() and private.file_hash(dst)==key:
                continue
            with tempfile.NamedTemporaryFile(dir=local,delete=False) as out,src.open('rb') as f:
                shutil.copyfileobj(f,out)
            temp=Path(out.name)
            if private.file_hash(temp)!=key:
                raise ValueError('failed track verification for '+dst.name)
            os.replace(temp,dst)
    data['music_requested']=music
    library.write_json(record,data)
    return data


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('index')
    parser.add_argument('private')
    parser.add_argument('target',help='isolated local NicJK mod directory')
    parser.add_argument('--profile',default='original/id1')
    parser.add_argument('--maps',help='comma-separated map names, omit for the entire profile')
    parser.add_argument('--scale',choices=private.SCALES,default='source')
    parser.add_argument('--music',action='store_true',help='copy already converted loose tracks on this machine')
    parser.add_argument('--without-navigation',action='store_true')
    parser.add_argument('--check',action='store_true',help='verify inputs and print a manifest without deploying')
    args=parser.parse_args()
    result=install(args.index,args.private,args.target,args.profile,args.scale,
                   args.maps.split(',') if args.maps else (),args.music,not args.without_navigation,args.check)
    print(json.dumps(result,sort_keys=True))


if __name__=='__main__':
    main()
