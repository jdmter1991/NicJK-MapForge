"""MapForge's private Quake workspace and its local campaign API.

The browser may choose installed data and named profiles. Executables, deployment
and save locations come only from the operator's process environment.
"""
from argparse import Namespace
import csv
from collections import Counter
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading
import time
import zipfile

from .. import config, bench
from . import library, private, media, navigation, inventory

ROOT=Path(config.ROOT).resolve()
WORK=Path(os.environ.get('MAPFORGE_QUAKE_WORK',ROOT/'work/quake/local')).resolve()
LIB=WORK/'library'
INDEX=LIB/'index.json'
OUT=WORK/'private'
GAME=Path(os.environ.get('MAPFORGE_QUAKE_GAME',WORK/'GameData')).resolve()
SAMPLER=Path(os.environ.get('MAPFORGE_QUAKE_GRID',WORK/'sim/Release/q1grid.exe')).resolve()
FFMPEG=os.environ.get('MAPFORGE_QUAKE_FFMPEG') or shutil.which('ffmpeg')
DEPLOY=GAME/'nicjk'
ALIAS=re.compile(r'q1_[a-z0-9_-]{1,39}\Z')
ELIGIBLE=('sp','dm','mp','ctf','horde','other')
lock=threading.RLock()
cancel=threading.Event()
state={'busy':False,'step':'Ready','current':0,'total':0,'failures':[],'last':[]}
def update(**changes):
    with lock:state.update(changes)

def record(message,failed=False):
    with lock:
        state['last']=(state['last']+[str(message)[:480]])[-20:]
        if failed:state['failures'].append(str(message)[:480])

def read(path,default=None):
    if not path.is_file():
        if default is not None:return default
        raise ValueError('Run a local scan or build first')
    return json.loads(path.read_text(encoding='utf-8'))

def slug(value):
    if not isinstance(value,str) or not ALIAS.fullmatch(value):
        raise ValueError('Invalid map alias')
    return value

def choose(index,request):
    profile=request.get('profile')
    if not isinstance(profile,str) or profile not in index['profiles']:
        raise ValueError('Select an installed edition and game')
    p=index['profiles'][profile]
    scale=request.get('scale','source')
    if scale not in private.SCALES:raise ValueError('Select source or JA scale')
    group=private.tag(p['edition'],p['game'],scale)
    return profile,p,group

def listing(request):
    index=read(INDEX,{'profiles':{},'root':inventory.DEFAULT_ROOT})
    profiles=[dict(key=k,title=v['name'],entry=v['entry'],edition=v['edition'],game=v['game'],
                   tracks=len(v['tracks']),program=bool(v['program']),maps=len(v['maps']),
                   issues=v['issues'][:20],missing=v['missing_exits'])
              for k,v in index['profiles'].items()]
    maps=[]
    report={}
    if profiles and request.get('profile') in index['profiles']:
        key,p,group=choose(index,request)
        ready={f.stem for f in (OUT/'pk3').glob('q1priv_*.pk3')}
        deployed={f.stem for f in DEPLOY.glob('q1priv_*.pk3')}
        music=read(OUT/'reports'/(group+'-music.json'),{})
        for name,m in p['maps'].items():
            if m['type'] not in ELIGIBLE:continue
            alias=private.alias(group,name)
            sound=m['music']
            track=music.get(str(sound.get('number','')),{}).get('status',sound.get('status','unknown'))
            maps.append(dict(name=name,alias=alias,title=m['title'],kind=m['type'],starts=m['starts'],
                exits=[e['to'] for e in m['exits']],track=sound.get('number'),music=track,
                unresolved=m['unresolved'],count=m['count'],built='q1priv_'+alias in ready,
                navigation='q1priv_nav_'+alias in ready,deployed='q1priv_'+alias in deployed))
        report=dict(program=p['program'].get('sha256',''),dependencies=p['dependencies'],
                    bank='q1priv_bank_'+group in ready,music=music,gameplay=private.identity(p,request.get('scale','source')))
    return dict(root=index['root'],profiles=profiles,maps=maps,profile=report,work=str(WORK),
        game=str(GAME),sampler=SAMPLER.is_file(),ffmpeg=bool(FFMPEG),client=(GAME/'nicjk.x86_64.exe').is_file())

def metadata(alias):
    alias=slug(alias)
    report=read(OUT/'reports'/(alias+'.json'),{})
    nav=read(OUT/'navigation'/(alias+'.json'),{})
    edits=read(OUT/'overrides'/(alias+'.json'),{})
    return report,nav,edits

def graph(alias):
    name=slug(alias)
    with zipfile.ZipFile(OUT/'pk3'/('q1priv_nav_'+name+'.pk3')) as z:
        return navigation.Graph(z.read('q1data/'+name+'.qng'))

def preview(request):
    alias=slug(request.get('alias'))
    report,doc,edits=metadata(alias)
    result={'build':report,'nav':{k:v for k,v in doc.items() if k!='objects'},'edits':edits}
    if not doc:return result
    g=graph(alias)
    np=navigation.np
    stride=max(1,math.ceil(len(g.nodes)/16000))
    result['floor']=np.round(g.xyz[::stride],1).tolist()
    objects=[o for o in doc['objects'] if o['classname'].startswith(
        ('item_','weapon_','info_player','trigger_changelevel','func_','trigger_teleport','trigger_push','trigger_hurt'))]
    result['objects']=objects
    goals={str(o['source']):o for o in objects}
    start=goals.get(str(request.get('from'))) or next((o for o in objects if o['classname'].startswith('info_player')),None)
    end=goals.get(str(request.get('to'))) or next((o for o in objects if o['classname']=='trigger_changelevel'),None)
    if start and end:
        route=g.path(start['nearest'],end['nearest'],deny=navigation.HAZARD|navigation.FORCEJUMP)
        result['route']=[dict(id=i,flags=f,source=s,xyz=g.xyz[i].tolist()) for i,f,s in route]
        result['from']=start['source']
        result['to']=end['source']
    return result

def overrides(body):
    alias=slug(body.get('alias'))
    report,doc,old=metadata(alias)
    if not doc or body.get('revision')!=doc['revision']:raise ValueError('Rebuild or refresh the navigation before editing')
    if old and old.get('revision')!=doc['revision']:raise ValueError('Review the stale overrides on disk before replacing them')
    new=body.get('edits')
    if not isinstance(new,list) or len(new)>512:raise ValueError('Use a list of at most 512 link edits')
    for edit in new:
        if not isinstance(edit,dict) or not re.fullmatch('[a-zA-Z0-9_-]{1,64}',str(edit.get('id',''))):
            raise ValueError('Each edit needs a stable identifier')
        for side in ['start','end']:
            point=edit.get(side)
            if not isinstance(point,list) or len(point)!=3 or not all(isinstance(v,(float,int)) and math.isfinite(v) and abs(v)<=1048576 for v in point):
                raise ValueError('Select two valid consecutive points')
    settings=dict(revision=doc['revision'],edits=new)
    g=graph(alias)
    g.edit(settings,doc['revision'])
    if any(o['state']!='applied' for o in g.overrides):raise ValueError('The selected directed link was not sampled')
    path=OUT/'overrides'/(alias+'.json')
    if old:library.write_json(path.with_suffix('.previous.json'),old)
    library.write_json(path,settings)
    return {'saved':len(new),'next':'Regenerate navigation to apply the edits'}

def validate(request,index):
    key,p,group=choose(index,request)
    names=request.get('maps')
    if not isinstance(names,list) or not names or len(names)>1024:
        raise ValueError('Choose between 1 and 1024 installed maps')
    if not all(isinstance(n,str) and n in p['maps'] and p['maps'][n]['type'] in ELIGIBLE for n in names):
        raise ValueError('Unrecognized or ineligible map')
    names=list(dict.fromkeys(names))
    materials=request.get('materials','classic')
    if materials not in ('classic','nquake'):raise ValueError('Select a supported material pack')
    brightness=float(request.get('brightness',1))
    if not .25<=brightness<=3:raise ValueError('Brightness must be between 0.25 and 3')
    scale=request.get('scale','source')
    cell=int(request.get('cell',24))
    if cell not in (16,20,24,32,40):raise ValueError('Unsupported grid spacing')
    deploy=DEPLOY if request.get('deploy') is True else None
    private.paths(index,OUT,deploy)
    args=Namespace(scale=scale,materials=materials,brightness=brightness,
                  force=request.get('force') is True,index=str(INDEX),maps=','.join(names),deploy=deploy)
    return key,p,group,names,args,cell

def build(body,navonly):
    index=read(INDEX)
    key,p,group,names,args,cell=validate(body,index)
    navigation_on=navonly or body.get('navigation',True)
    if navigation_on and not SAMPLER.is_file():raise ValueError('Build q1grid or configure MAPFORGE_QUAKE_GRID first')
    update(total=len(names))
    private._mounts.clear()
    try:
        if not navonly and p['program']:
            update(step='Checking the local model, sound and logic bank')
            fs,_=private.mount(index['root'],p['edition'],p['game'],'classic')
            bank=media.build_bank(fs,p,group,OUT,args.deploy,args.force,index['root'])
            if bank['issues']:record(str(bank['issues']),True)
            if body.get('music',True) and not cancel.is_set():
                update(step='Resolving local music')
                media.convert_music(fs,p,group,OUT,FFMPEG,args.deploy)
        for i,job in enumerate(private.jobs(index,[key],OUT,args)):
            if cancel.is_set():break
            alias=private.alias(group,job['info']['name'])
            try:
                if not navonly:
                    update(step='Building '+alias)
                    result=private.compile_one(job)
                    record(alias+' · '+result['status'])
                if navigation_on and not cancel.is_set():
                    update(step='Tracing '+alias)
                    result=navigation.build(OUT,alias,SAMPLER,cell,args.deploy)
                    record(alias+' · navigation '+str(result[1:]))
            except Exception as error:
                record(alias+' · '+str(error),True)
                library.write_json(OUT/'errors'/(alias+'.json'),{'alias':alias,'error':str(error)})
            update(current=i+1)
    finally:
        private._mounts.clear()

def launch(body):
    index=read(INDEX)
    key,p,group=choose(index,body)
    name=body.get('name')
    mode=body.get('mode')
    rules=body.get('rules','ja')
    if rules not in ('ja','hybrid','classic'):raise ValueError('Choose Jedi Academy, Hybrid or Classic gameplay')
    if mode not in ('solo','coop','dm','tdm','ja'):raise ValueError('Unknown session')
    if mode!='ja' and not p['program']:raise ValueError('This profile does not have compatible campaign logic')
    if name not in p['maps']:raise ValueError('Choose a local map')
    alias=private.alias(group,name)
    exe=GAME/'nicjk.x86_64.exe'
    if not exe.is_file() or not (DEPLOY/'jampgamex86_64.dll').is_file():raise ValueError('Missing isolated NicJK build')
    required=[alias]
    if mode!='ja':required+=['bank_'+group,'nav_'+alias]
    for part in required:
        path=DEPLOY/('q1priv_'+part+'.pk3')
        if not path.is_file() or private.file_hash(path)!=private.file_hash(OUT/'pk3'/path.name):
            raise ValueError('Build and deploy the current '+part+' first')
    level=int(body.get('skill',1))
    bots=int(body.get('bots',3))
    if level not in range(4) or bots not in range(26):raise ValueError('Check skill and bot count')
    home=WORK/'profiles'/'studio'
    (home/'nicjk').mkdir(exist_ok=True,parents=True)
    (home/'base').mkdir(exist_ok=True)
    settings={'fs_basepath':GAME,'fs_homepath':home,'fs_game':'nicjk','cl_allowDownload':0,'sv_allowDownload':0,
        'sv_httpDownloads':0,'sv_pure':0,'net_ip':'127.0.0.1','net_port':29345,'r_fullscreen':0,
        'sv_maxclients':max(8,bots+3),'g_gametype':5 if mode in ('coop','solo') and rules=='classic' else 0,
        'bot_enable':1,'bot_minplayers':bots+1 if mode=='ja' else 0,
        'g_quakeSession':mode if mode!='ja' else 'off','g_quakePractice':1,'g_quakeSkill':level,
        'g_quakeRules':rules,'g_quakeSeats':max(4,bots+1),'g_quakeFill':0 if mode=='solo' else bots+1,
        'g_quakeSaberOnly':1,'g_quakeForcePreset':1,
        'g_quakeConfirm':1,'logfile':2,'com_introplayed':1}
    args=[str(exe)]
    for k,v in settings.items():args+=['+set',k,str(v)]
    args+=['+map',alias]
    lockpath=Path(config.path(config.load(),'bench_lock') or ROOT.parent/'bench.lock')
    update(step='Waiting for the shared test bench')
    while not cancel.is_set():
        mine=bench.try_claim(lockpath,'mapforge-q1','studio '+alias,settle=3)
        if mine:break
        cancel.wait(4)
    else:return
    try:
        if cancel.is_set():return
        update(step='Practice in progress. Close the game to finish')
        proc=subprocess.Popen(args,cwd=GAME,stdin=subprocess.DEVNULL)
        code=proc.wait()
        if code:raise RuntimeError('Practice ended with exit code '+str(code))
    finally:
        bench.release(lockpath,mine)

def run(action,body):
    try:
        if action=='scan':
            root=Path(body.get('root') or inventory.DEFAULT_ROOT)
            if not root.is_absolute() or str(root).startswith(('//','\\\\')) or not root.is_dir():
                raise ValueError('Choose an absolute local Quake install folder')
            update(step='Reading installed game data')
            result=library.scan(root,LIB)
            record(str(len(result['profiles']))+' local profiles found')
        elif action in ('build','navigation'):build(body,action=='navigation')
        elif action=='play':launch(body)
        else:raise ValueError('Unknown job')
        update(step='Cancelled' if cancel.is_set() else 'Finished with errors' if state['failures'] else 'Finished')
    except Exception as error:
        record(str(error),True)
        update(step='Stopped')
    finally:
        with lock:
            state['busy']=False
            state['ended']=time.time()
            try:library.write_json(WORK/'last-job.json',state)
            except OSError:pass

def api(method,action,request):
    if not isinstance(request,dict):raise ValueError('Expected an object')
    if method=='GET':
        if action=='catalog':return listing(request)
        if action=='status':
            with lock:return json.loads(json.dumps(state))
        if action=='preview':return preview(request)
        if action=='report':
            a,b,c=metadata(request.get('alias'))
            return dict(build=a,navigation=b,overrides=c)
    if method=='POST':
        with lock:
            if action=='cancel':
                cancel.set()
                return {'message':'Stopping between stages. Close any running game normally.'}
            if state['busy']:raise ValueError('A local Quake job is already running')
            if action=='edits':return overrides(request)
            if action in ('build','scan','navigation','play'):
                cancel.clear()
                update(busy=True,step='Starting',current=0,total=0,failures=[],last=[],started=time.time(),ended=None)
                threading.Thread(target=run,args=(action,request),daemon=True,name='quake-local').start()
                return {'started':True}
    raise ValueError('Unknown Quake workspace action')
