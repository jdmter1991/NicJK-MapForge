"""Materialize owner-only input for q1check. Never use as a distribution directory."""
import argparse
import json
from pathlib import Path
import re
from .private import paths, profiles, mount, verified


def stage(index,destination,selection="official",models_only=False):
    root=paths(index,destination,None)
    for k in profiles(index,selection):
        p=index["profiles"][k]
        if not p.get("program"):
            continue
        fs,_=mount(index['root'],p['edition'],p['game'],'classic')
        out=root/p['edition']/p['game']
        out.mkdir(parents=True,exist_ok=True)
        if not models_only:
            (out/'progs.dat').write_bytes(verified(fs,'progs.dat',p['program']['sha256']))
        models=maps=0
        for path in sorted({s for source in fs.sources for s in source.entries
                            if re.fullmatch(r'maps/b_[a-z0-9_+-]+\.bsp',s)}):
            (out/Path(path).name).write_bytes(fs.read(path))
            models+=1
        for name,info in p['maps'].items():
            if not re.fullmatch('[a-z0-9_+-]+',name):
                continue
            if name.startswith('b_') or models_only or info['type'] in ('bmodel','test','unreadable'):
                continue
            else:
                maps+=1
            source='maps/'+name
            (out/(name+'.bsp')).write_bytes(verified(fs,source+'.bsp',info['sha256']))
            if fs.exists(source+'.ent'):
                (out/(name+'.ent')).write_bytes(fs.read(source+'.ent'))
        print(k,maps,'maps',models,'external models')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('index',type=Path)
    parser.add_argument('destination')
    parser.add_argument('--profile',default='official')
    parser.add_argument('--models-only',action='store_true')
    a=parser.parse_args()
    stage(json.loads(a.index.read_text(encoding='utf-8')),a.destination,a.profile,a.models_only)
