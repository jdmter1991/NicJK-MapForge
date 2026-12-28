"""Build the profile's model and sound bank, and an optional private music cache.

No tracks are included in PK3s. Dedicated hosts need no music or playback device.
"""
import argparse
from pathlib import Path
import json
import os
import re
import shutil
import subprocess
import tempfile

from . import library, skeletal
from .alias import Models
from .private import cache_id, code_id, deploy, file_hash, mount, package, paths, profiles, tag, verified
from .textures import Palette


def convert_music(fs,p,group,dest,ffmpeg,deployment=None):
    tracks={}
    cache=dest/'audio'/group
    cache.mkdir(exist_ok=True,parents=True)
    for k,item in sorted(p['tracks'].items(),key=lambda x:int(x[0])):
        n=int(k)
        label=f'track{n:02d}.mp3'
        final=cache/label
        source=item['name']
        if item['status']!='available':
            tracks[k]={'status':'unsupported','source':source}
            continue
        data=fs.read(source)
        if not data:
            tracks[k]={'status':'unavailable','source':source}
            continue
        digest=library.sha(data)
        stamp=cache/(label+'.sha256')
        if not (final.is_file() and stamp.exists() and stamp.read_text()==digest):
            if source.endswith('.mp3'):
                final.write_bytes(data)
            elif not ffmpeg:
                tracks[k]={'status':'ffmpeg not found','source':source}
                continue
            else:
                tmp=cache/(label+'.tmp')
                cmd=[ffmpeg,'-hide_banner','-loglevel','error','-nostdin','-y',
                     '-protocol_whitelist','pipe','-f',{'.ogg':'ogg','.flac':'flac','.wav':'wav'}[Path(source).suffix],
                     '-i','pipe:0','-vn','-map_metadata','-1','-ar','44100','-ac','2','-c:a','libmp3lame',
                     '-b:a','256k','-f','mp3',str(tmp)]
                result=subprocess.run(cmd,input=data,capture_output=True,timeout=240,
                                      creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                if result.returncode or not tmp.is_file() or tmp.stat().st_size<100:
                    tracks[k]={'status':'conversion failed','error':result.stderr.decode('utf-8','replace')[:256]}
                    continue
                os.replace(tmp,final)
            stamp.write_text(digest)
        if deployment:
            folder=Path(deployment)/'music'/'q1'/group
            folder.mkdir(exist_ok=True,parents=True)
            out=folder/label
            if not out.is_file() or file_hash(out)!=file_hash(final):
                temp=folder/(label+'.pending')
                shutil.copyfile(final,temp)
                os.replace(temp,out)
        tracks[k]={'status':'ready','source':source,'hash':digest,'local':label}
        print(group,source,'->',label,flush=True)
    library.write_json(dest/'reports'/(group+'-music.json'),tracks)


def catalog(models,sounds):
    lines=['Q1A1']
    for i,m in enumerate(models,1):
        bases=' '.join(f'{v:.6g}' for v in m['mins']+m['maxs'])
        lines.append(f"M {i} {m['kind']} {m['flags']} {len(m['frames'])} {len(m['skins'])} {m['name']} {bases} {m.get('unit',1)}")
        for kind,groups in (('F',m['frames']),('K',m['skins'])):
            for j,(at,times) in enumerate(groups):
                if at!=j or len(times)>1:
                    lines.append(f'{kind} {i} {j} {at} {len(times)} '+' '.join(str(x) for x in times))
    for i,name in enumerate(sounds,1):
        lines.append(f'S {i} {name[6:]}')
    return '\n'.join(lines)+'\n'


def build_bank(fs,p,group,dest,deployment,force,root=None):
    allowed=r'[a-z0-9_+\-./]+'
    names=sorted({n for s in fs.sources for n in s.entries if
                  (n.startswith('progs/') and n.endswith(('.mdl','.spr'))) or
                  (n.startswith('maps/b_') and n.endswith('.bsp'))})
    sounds=sorted({n for s in fs.sources for n in s.entries if n.startswith('sound/') and n.endswith('.wav')})
    for n in names+sounds:
        if not re.fullmatch(allowed,n) or len(n)>=96:
            raise ValueError(f'nonportable media name {n}')
    resources={n:library.sha(fs.read(n)) for n in names+sounds+['gfx/palette.lmp']}
    rigs=skeletal.sources(root,p)
    for name,parts in rigs.items():
        resources['rig/'+name]=[library.sha(b) for b in parts]
    logic=p['program']['sha256']
    program=verified(fs,'progs.dat',logic)
    key=cache_id([resources,logic,code_id(['alias','media','textures','skeletal'])])
    output=dest/'pk3'/('q1priv_bank_'+group+'.pk3')
    report=dest/'reports'/(group+'-bank.json')
    if not force and report.is_file() and output.is_file():
        old=json.loads(report.read_text())
        if old.get('key')==key and old.get('package_hash')==file_hash(output):
            if deployment:
                deploy(output,deployment,old['package_hash'])
            return old
    with tempfile.TemporaryDirectory(prefix=group+'-',dir=dest/'work') as directory:
        stage=Path(directory)
        modelbank=Models(stage,group,Palette(fs.read('gfx/palette.lmp')))
        models=[]
        issues={}
        for name in names:
            try:
                models.append(modelbank.add(len(models)+1,name,fs.read(name)))
            except (ValueError,IndexError,OverflowError) as err:
                issues[name]=str(err)
        for i,model in enumerate(models,1):
            if model['name'] in rigs:
                try:
                    model['skeletal']=skeletal.bake(modelbank,i,model,rigs[model['name']])
                except (ValueError,OverflowError) as err:
                    model['alias_fallback']=str(err)
        base=stage/'sound'/'q1'/group
        base.mkdir(parents=True,exist_ok=True)
        for i,n in enumerate(sounds,1):
            audio=fs.read(n)
            if not audio.startswith(b'RIFF') or audio[8:12]!=b'WAVE':
                issues[n]='invalid wave'
                continue
            (base/f's{i}.wav').write_bytes(audio)
        (stage/'shaders').mkdir(exist_ok=True)
        (stage/'shaders'/('q1bank_'+group+'.shader')).write_text(''.join(modelbank.shaders),encoding='ascii')
        d=stage/'q1data'
        d.mkdir()
        (d/(group+'.qvm6')).write_bytes(program)
        (d/(group+'.qma')).write_text(catalog(models,sounds),encoding='ascii')
        # b_exbox and similar objects can be live solids with their own clipnodes.
        for i,model in enumerate(models,1):
            if model['kind']==1:
                (d/f'{group}_{i}.qbc').write_bytes(fs.read(model['name']))
        loc={}
        for path in ('localization/loc_english.txt','localization/loc_english_mod.txt'):
            if not fs.exists(path):
                continue
            for line in fs.read(path).decode('utf-8-sig','replace').splitlines():
                match=re.match(r'^\s*([a-zA-Z0-9_]+)\s*=\s*"(.*)"',line)
                if match:
                    loc[match[1].lower()]=match[2]
        if loc:
            (d/(group+'.qloc')).write_text(''.join(k+' '+v+'\n' for k,v in sorted(loc.items())),encoding='utf-8')
        digest=package(stage,output)
        data={'key':key,'package_hash':digest,'program_hash':logic,'models':models,'sounds':sounds,
              'issues':issues,'resources':resources,'localizations':len(loc)}
        library.write_json(report,data)
        if deployment:
            deploy(output,deployment,digest)
        return data


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('index')
    parser.add_argument('destination')
    parser.add_argument('--profile',default='original/id1')
    parser.add_argument('--scale',choices=('source','ja'),default='source')
    parser.add_argument('--deploy')
    parser.add_argument('--music',action='store_true')
    parser.add_argument('--ffmpeg',default=shutil.which('ffmpeg'))
    parser.add_argument('--force',action='store_true')
    args=parser.parse_args()
    index=json.loads(Path(args.index).read_text(encoding='utf-8'))
    dest=paths(index,args.destination,args.deploy)
    failed=[]
    for key in profiles(index,args.profile):
        p=index['profiles'][key]
        if not p['program']:
            print('No supported program',key)
            continue
        try:
            fs,_=mount(index['root'],p['edition'],p['game'],'classic')
            group=tag(p['edition'],p['game'],args.scale)
            bank=build_bank(fs,p,group,dest,args.deploy,args.force,index['root'])
            print(key,len(bank['models']),'models',len(bank['sounds']),'sounds',bank['issues'],flush=True)
            if bank['issues']:
                failed.append(key)
            if args.music:
                convert_music(fs,p,group,dest,args.ffmpeg,args.deploy)
        except Exception as exc:
            print(key,repr(exc),flush=True)
            failed.append(key)
    return int(bool(failed))


if __name__=='__main__':
    raise SystemExit(main())
