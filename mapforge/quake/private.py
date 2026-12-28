"""Build local-only map packages and a campaign cache. Independently installed on each machine.

python -m mapforge.quake.private INDEX DEST --profile original/id1 --maps start,e1m1,e1m2
"""
import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import time
import traceback
import zipfile

from . import library
from .pak import canonical
from .bsp import Bsp, parse_entities
from .rbsp import Compiler
from .textures import HdSource, MaterialBuilder, Palette
from .inventory import hd_sources

FORMAT = 1
SCALES = {'source':1., 'ja':1.125}
VERSION = 'native-rbsp-1'


def tag(edition,game,scale):
    if edition not in ('original','rerelease') or not library.SAFE.fullmatch(game) or len(game)>14:
        raise ValueError('invalid game or edition')
    return edition[0]+'_'+game+('_ja' if scale=='ja' else '')


def alias(group,name):
    if not library.SAFE.fullmatch(name) or not library.SAFE.fullmatch(group):
        raise ValueError('unsafe map name')
    value = 'q1_'+group+'_'+name
    if len(value)>42:
        raise ValueError('needs a short map alias: '+value)
    return value


def file_hash(path):
    with open(path,'rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()


def cache_id(data):
    return library.sha(json.dumps(data,sort_keys=True,allow_nan=False).encode())


def code_id(files):
    return cache_id({f:file_hash(Path(__file__).with_name(f+'.py')) for f in files})


def package(stage, path):
    path.parent.mkdir(exist_ok=True,parents=True)
    tmp=path.with_suffix('.tmp')
    with zipfile.ZipFile(tmp,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=3) as z:
        for f in sorted(stage.rglob('*')):
            if not f.is_file():
                continue
            name=canonical(f.relative_to(stage).as_posix())
            if not name.startswith(('maps/','textures/','shaders/','q1data/','models/q1/','botroutes/',
                                    'levelshots/','scripts/','sound/q1/','gfx/q1/')):
                raise ValueError('unexpected package member '+name)
            if name.endswith(('.dll','.exe','.cfg','.so','.qvm','.bat','.cmd','.ps1')):
                raise ValueError('native or command file in package')
            info=zipfile.ZipInfo(name,(1980,1,1,0,0,0))
            info.external_attr=0o600<<16
            z.writestr(info,f.read_bytes(),compress_type=zipfile.ZIP_DEFLATED,compresslevel=3)
    with zipfile.ZipFile(tmp) as z:
        if z.testzip():
            raise ValueError('package failed CRC verification')
    os.replace(tmp,path)
    return file_hash(path)


def deploy(pkg, target, expected):
    target=Path(target).resolve()
    if not pkg.name.startswith('q1priv_') or pkg.suffix!='.pk3':
        raise ValueError('only private generated packages may be deployed')
    target.mkdir(exist_ok=True,parents=True)
    dest=target/pkg.name
    if dest.exists() and file_hash(dest)==expected:
        return
    tmp=dest.with_suffix('.pending')
    shutil.copyfile(pkg,tmp)
    if file_hash(tmp)!=expected:
        raise ValueError('failed package verification')
    os.replace(tmp,dest)


def verified(fs,entry,digest):
    data=fs.read(entry)
    if not data or library.sha(data)!=digest:
        raise ValueError('source changed or absent, rescan '+entry)
    return data


_mounts={}
def mount(root,edition,game,materials):
    key=(root,edition,game,materials)
    if key not in _mounts:
        fs,issues=library.profile(root,edition,game)
        if any('error' in i or 'missing' in i for i in issues):
            raise ValueError(str(issues)[:512])
        _mounts[key]=fs,HdSource(hd_sources(root)) if materials=='nquake' else None
    return _mounts[key]


def compile_one(job):
    start=time.perf_counter()
    dest=Path(job['output'])
    info=job['info']
    name=info['name']
    group=tag(job['edition'],job['game'],job['scale'])
    label=alias(group,name)
    output=dest/'pk3'/('q1priv_'+label+'.pk3')
    report=dest/'reports'/(label+'.json')
    settings={k:job[k] for k in ('scale','materials','brightness','version','code','logic','id','deps')}
    key=cache_id([settings,info['sha256'],info['entity_sha256']])
    if report.is_file() and output.is_file() and not job['force']:
        old=json.loads(report.read_text(encoding='utf-8'))
        if old.get('key')==key and old.get('package_hash')==file_hash(output):
            if job['deploy']:
                deploy(output,job['deploy'],old['package_hash'])
            return {'alias':label,'status':'cached'}
    fs,hd=mount(job['root'],job['edition'],job['game'],job['materials'])
    raw=verified(fs,'maps/'+name+'.bsp',info['sha256'])
    b=Bsp(raw,name)
    override=None
    if info.get('external_entities'):
        override=verified(fs,'maps/'+name+'.ent',info['entity_sha256'])
        b.entities=parse_entities(override.split(b'\0')[0].decode('latin1'))
    scale=SCALES[job['scale']]
    with tempfile.TemporaryDirectory(prefix=label+'-',dir=dest/'work') as directory:
        stage=Path(directory)
        for sub in ('maps','shaders','q1data','scripts'):
            (stage/sub).mkdir()
        palette=Palette(fs.read('gfx/palette.lmp'))
        water_alpha=float(b.entities[0].get('wateralpha','1'))
        materials=MaterialBuilder(label,job['materials'],str(stage),palette,hd=hd,mapname=name,
                                  water_alpha=max(.05,min(1.,water_alpha)))
        comp=Compiler(b,materials,scale,fs.read('maps/'+name+'.lit'),job['brightness'])
        result=comp.build(label)
        (stage/'maps'/(label+'.bsp')).write_bytes(result)
        (stage/'shaders'/(label+'.shader')).write_text(materials.shader_text(),encoding='ascii')
        (stage/'q1data'/(label+'.bspq')).write_bytes(raw)
        if override is not None:
            (stage/'q1data'/(label+'.entq')).write_bytes(override)
        gameplay=cache_id([FORMAT,job['id'],name,info['sha256'],info['entity_sha256'],scale])
        (stage/'q1data'/(label+'.qmf')).write_text(
            f"Q1M{FORMAT} {group} {name} {scale:.5f} {gameplay} {job['id']} {int(bool(job['logic']))}\n",encoding='ascii')
        if info['type'] in ('dm','mp') and info['starts'].get('info_player_deathmatch',0)>=2:
            title=''.join(c for c in info['title'] if ' '<=c<='~' and c not in '"\\{};')[:96]
            (stage/'scripts'/(label+'.arena')).write_text(
                '{\nmap "'+label+'"\nlongname "'+title+'"\ntype "ffa team duel powerduel"\n}\n',encoding='ascii')
        digest=package(stage,output)
        data={'key':key,'alias':label,'settings':settings,'package_hash':digest,
              'source':job['edition']+'/'+job['game']+'/'+name,'map_hash':library.sha(result),
              'gameplay_hash':gameplay,'stats':comp.stats,'materials':materials.report,
              'seconds':round(time.perf_counter()-start,3),'music':info['music'],
              'starts':info['starts'],'exits':info['exits'],'unresolved':info['unresolved'],
              'status':'built'}
        library.write_json(report,data)
        if job['deploy']:
            deploy(output,job['deploy'],digest)
    return {k:data[k] for k in ('alias','status','seconds')}


def identity(p,scale):
    # Cosmetic resources and music never participate in a join decision.
    return cache_id([FORMAT,p['id'],scale,p['program'].get('sha256',''),
        {k:(v.get('sha256'),v.get('entity_sha256')) for k,v in sorted(p['maps'].items())
         if v['type'] in ('sp','dm','mp','horde','ctf','other')}])


def profiles(index,selection):
    if selection=='all':
        return list(index['profiles'])
    if selection=='official':
        return [k for k,p in index['profiles'].items() if p['game'] in library.GAMES]
    return selection.split(',')


def paths(index,destination,deployment=None):
    root=Path(index['root']).resolve()
    dest=Path(destination).resolve()
    for path in [dest]+([Path(deployment).resolve()] if deployment else []):
        if root in (path,*path.parents):
            raise ValueError('choose a private path outside the game installation')
    (dest/'work').mkdir(exist_ok=True,parents=True)
    return dest


def jobs(index,keys,dest,args):
    code=code_id(['rbsp','bsp','lightstyles','lightimport','textures'])
    selection=args.maps.split(',') if args.maps else None
    for key in keys:
        p=index['profiles'][key]
        group=tag(p['edition'],p['game'],args.scale)
        folder=Path(args.index).parent
        files={}
        for profile in p['dependencies']+[key]:
            resources=folder/profile/'resources.json'
            if resources.is_file():
                files.update(json.loads(resources.read_text(encoding='utf-8')))
        if args.materials=='nquake':
            extra=folder/'original/qw/resources.json'
            if extra.exists():
                extra=json.loads(extra.read_text(encoding='utf-8'))
                files.update({k:v for k,v in extra.items() if k.startswith('textures/')})
        for name in selection or sorted(p['maps'], key=lambda x:(x!='start',x)):
            if name not in p['maps']:
                raise ValueError(f'{key}: missing installed map {name}')
            info=p['maps'][name]
            if info['type'] in ('unreadable','bmodel','test'):
                continue
            deps=cache_id({k:v for k,v in files.items() if k in ('maps/'+name+'.lit','gfx/palette.lmp')
                           or (args.materials=='nquake' and k.startswith('textures/'))})
            yield dict(root=index['root'],edition=p['edition'],game=p['game'],info=info,group=group,
                       output=str(dest),scale=args.scale,materials=args.materials,brightness=args.brightness,
                       code=code,version=VERSION,deps=deps,logic=p['program'].get('sha256',''),
                       id=identity(p,args.scale),deploy=args.deploy,force=args.force)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('index')
    parser.add_argument('destination')
    parser.add_argument('--profile',default='original/id1',help='edition/game or comma-list, official, all')
    parser.add_argument('--maps',help='comma-separated names, default all in profile')
    parser.add_argument('--materials',choices=['classic','nquake'],default='classic')
    parser.add_argument('--scale',choices=SCALES,default='source')
    parser.add_argument('--brightness',type=float,default=1.)
    parser.add_argument('--workers',type=int,default=1)
    parser.add_argument('--force',action='store_true')
    parser.add_argument('--deploy',metavar='PRIVATE_GAME_FOLDER')
    args=parser.parse_args()
    if not (.1<=args.brightness<=3 and 1<=args.workers<=8):
        parser.error('brightness must be 0.1–3 and workers 1–8')
    index=json.loads(Path(args.index).read_text(encoding='utf-8'))
    dest=paths(index,args.destination,args.deploy)
    keys=profiles(index,args.profile)
    tasks=list(jobs(index,keys,dest,args))
    failures=0
    with ProcessPoolExecutor(args.workers) as pool:
        futures={pool.submit(compile_one,job):job for job in tasks}
        for i,future in enumerate(as_completed(futures)):
            job=futures[future]
            try:
                result=future.result()
                old=dest/'errors'/(job['group']+'_'+job['info']['name']+'.json')
                if old.is_file():
                    # Preserve the old diagnostic in history without marking a successful retry failed.
                    history=dest/'history'
                    history.mkdir(exist_ok=True)
                    old.replace(history/(old.stem+'-'+str(old.stat().st_mtime_ns)+'.json'))
            except Exception:
                failures+=1
                result={'alias':job['group']+'_'+job['info']['name'],'status':'failed','trace':traceback.format_exc()}
                library.write_json(dest/'errors'/(result['alias']+'.json'),result)
            print(i+1,'/',len(tasks),json.dumps(result,ensure_ascii=True),flush=True)
    print(len(tasks),'maps,',failures,'failed',flush=True)
    return int(failures>0)


if __name__=='__main__':
    raise SystemExit(main())
