"""Directed navigation derived from the exact packaged collision. Owner-only output.

Run after quake.private. Compile codemp/quake as a standalone CMake project
for q1grid. The sampler uses the same validated hulls and sweeps as the server.
"""
import argparse
from collections import defaultdict, Counter, deque
from concurrent.futures import ProcessPoolExecutor, as_completed
import hashlib
import heapq
import itertools
import json
import math
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import time
import zipfile

import numpy as np

from . import library
from .bsp import Bsp, parse_entities
from .private import cache_id, code_id, deploy, file_hash, package

MAGIC=0x314e3151
VERSION=1
HEADER=struct.Struct('<6I')
NODE=np.dtype([('pos','<f4',(3,)),('first','<i4'),('count','<i4'),('flags','<i4')])
EDGE=np.dtype([('to','<i4'),('flags','<i4'),('source','<i4'),('cost','<f4')])
STEP,JUMP,DROP,SWIM,DOOR,PLATFORM,TELEPORT,HAZARD,PUSH,DIVE,LADDER,FORCEJUMP=[1<<i for i in range(12)]
KINDS=dict(step=STEP,jump=JUMP,drop=DROP,swim=SWIM,door=DOOR,platform=PLATFORM,
           teleport=TELEPORT,hazard=HAZARD,push=PUSH,dive=DIVE,force=FORCEJUMP)


def number(e,k,default=0):
    try:
        v=float(e.get(k,default))
        return v if math.isfinite(v) else default
    except (ValueError,TypeError):
        return default


def bounds(b,e):
    if e.get('model','').startswith('*'):
        m=b.models[int(e['model'][1:])]
        return np.asarray(m['mins'],float),np.asarray(m['maxs'],float)
    xyz=np.fromstring(e.get('origin','0 0 0'),dtype=float,sep=' ')
    if len(xyz)!=3 or not np.isfinite(xyz).all():
        raise ValueError('invalid entity origin')
    return xyz-1,xyz+1


class Graph:
    def __init__(self,data):
        magic,version,self.crc,self.cell,n,m=HEADER.unpack_from(data)
        if (magic!=MAGIC or version!=VERSION or self.cell not in range(12,49)
            or n>750000 or m>10000000 or len(data)!=24+n*24+m*16):
            raise ValueError('bad navigation header')
        self.nodes=np.frombuffer(data,dtype=NODE,count=n,offset=24).copy()
        self.edges=np.frombuffer(data,dtype=EDGE,count=m,offset=24+n*24).copy()
        if (np.any(self.nodes['count']<0) or self.nodes['count'].sum()!=m or
            not np.array_equal(self.nodes['first'],np.cumsum(self.nodes['count'])-self.nodes['count']) or
            not np.isfinite(self.nodes['pos']).all() or np.any(self.edges['to']<0)
            or np.any(self.edges['to']>=n) or not np.isfinite(self.edges['cost']).all()
            or np.any(self.edges['cost']<=0)):
            raise ValueError('bad navigation data')
        self.xyz=self.nodes['pos']
        self.grid=defaultdict(list)
        for i,(x,y,z) in enumerate(self.xyz.tolist()):
            self.grid[round(x/self.cell),round(y/self.cell)].append(i)
        self.objects=[]
        self.overrides=[]
        self.extra=defaultdict(list)

    def bytes(self):
        return (HEADER.pack(MAGIC,VERSION,self.crc,self.cell,len(self.nodes),len(self.edges))+
                self.nodes.tobytes()+self.edges.tobytes())

    def in_box(self,low,high):
        lo,hi=np.floor(low/self.cell).astype(int),np.ceil(high/self.cell).astype(int)
        if (hi[0]-lo[0])*(hi[1]-lo[1])>40000:
            return np.flatnonzero(((self.xyz>=low)&(self.xyz<=high)).all(axis=1))
        ids=[j for x in range(lo[0],hi[0]+1) for y in range(lo[1],hi[1]+1)
             for j in self.grid.get((x,y),())]
        if not ids:
            return np.array([],dtype=int)
        p=self.xyz[ids]
        return np.array(ids,dtype=int)[((p>=low)&(p<=high)).all(axis=1)]

    def nearest(self,point,radius=120,dz=96):
        p=np.array(point,float)
        if p.shape!=(3,) or not np.isfinite(p).all():return -1
        box=np.array([radius,radius,dz])
        ids=self.in_box(p-box,p+box)
        if len(ids)==0:return -1
        diff=(self.xyz[ids]-p)*[1,1,1.3]
        return int(ids[np.argmin((diff*diff).sum(axis=1))])

    def links(self,i):
        n=self.nodes[i]
        return self.edges[n['first']:n['first']+n['count']]

    def path(self,start,end,deny=FORCEJUMP,blocked=(),penalties=None):
        """Directed least-cost route. Teleports make pure Euclidean A* inadmissible."""
        a=int(start) if isinstance(start,(int,np.integer)) else self.nearest(start)
        b=int(end) if isinstance(end,(int,np.integer)) else self.nearest(end)
        if min(a,b)<0 or max(a,b)>=len(self.nodes):return []
        dist={a:0}
        prev={}
        q=[(0,a)]
        penalties=penalties or {}
        blocked=set(blocked)
        while q:
            cost,i=heapq.heappop(q)
            if i==b:break
            if cost>dist[i]:continue
            for edge in self.links(i).tolist():
                j,flags,source,base=edge
                if flags&deny or (i,j) in blocked:continue
                value=cost+base+penalties.get((i,j),0)
                if value>=dist.get(j,math.inf):continue
                dist[j]=value;prev[j]=(i,flags,source)
                heapq.heappush(q,(value,j))
        if b not in dist:return []
        result=[]
        k=b
        while k!=a:
            i,flags,source=prev[k]
            result.append((k,flags,source))
            k=i
        return [(a,0,-1)]+result[::-1]

    def annotate(self,b):
        targets=defaultdict(list)
        triggers=defaultdict(list)
        for i,e in enumerate(b.entities):
            if e.get('targetname'):targets[e['targetname']].append(i)
            if e.get('target'):triggers[e['target']].append(i)
        for i,e in enumerate(b.entities):
            c=e.get('classname','')
            if not c.startswith(('info_player','trigger_','func_','weapon_','item_','monster_','path_corner')):
                continue
            lo,hi=bounds(b,e)
            center=(lo+hi)*.5
            j=self.nearest(center)
            linked=targets.get(e.get('target',''),[])
            actions=triggers.get(e.get('targetname',''),[])
            o=dict(source=i,classname=c,center=center.tolist(),mins=lo.tolist(),maxs=hi.tolist(),
                   nearest=j,opens=linked,controls=actions,flags=int(number(e,'spawnflags')),affected=0)
            for key in ('map','target','targetname','killtarget','wait','speed','height','lip','angle','health','model'):
                if key in e:o[key]=e[key]
            self.objects.append(o)
            flags=0
            if c in ('func_door','func_door_secret','func_wall','func_episodegate','func_bossgate'):
                flags=DOOR
            elif c in ('func_plat','func_train'):flags=PLATFORM
            elif c=='trigger_hurt':flags=HAZARD
            elif c=='trigger_teleport':flags=TELEPORT
            elif c=='trigger_push':flags=PUSH
            if not flags:continue
            near=self.in_box(lo-[16,16,32],hi+[16,16,24])
            o['affected']=len(near)
            if len(near):o['nearest']=int(near[np.argmin(np.sum((self.xyz[near]-center)**2,axis=1))])
            if flags==TELEPORT and linked:
                p,q=bounds(b,b.entities[linked[0]])
                dest=self.nearest(.5*(p+q)+[0,0,20])
                o['destination']=dest
                # Thin trigger faces can lie entirely between the last two grid
                # samples. The controller must walk into the actual volume.
                margin=self.cell*.75
                approach=self.in_box(lo-[16+margin,16+margin,32],hi+[16+margin,16+margin,24])
                o['approach']=len(approach)
                for n in approach:
                    if dest>=0 and int(n)!=dest:
                        self.extra[int(n)].append((dest,TELEPORT,i,48.+float(np.linalg.norm(self.xyz[n,:2]-center[:2]))))
                for n in near:
                    self.links(n)['cost']+=5000 if not e.get('targetname') else 200
            elif c=='func_plat' or (c=='func_door' and number(e,'angle') in (-1,-2) and
                                     min(hi[:2]-lo[:2])>=54):
                height=number(e,'height') or (hi[2]-lo[2]+2-number(e,'lip',8))
                high=hi[2]+25
                if number(e,'angle')==-1 and c=='func_door':high+=height
                low=high-height
                # Board and leave the platform at actual rim samples. Never invent
                # a reverse link for a drop or a non-returning train.
                ring=self.in_box(np.r_[lo[:2]-58,low-22],np.r_[hi[:2]+58,high+22])
                lower=[int(n) for n in ring if abs(self.xyz[n,2]-low)<22]
                upper=[int(n) for n in ring if abs(self.xyz[n,2]-high)<22]
                speed=number(e,'speed') or (150 if c=='func_plat' else 100)
                if speed<=0:continue
                o.update(bottom=low,top=high,ride=height/speed,boarding=len(lower),landing=len(upper))
                if height>22 and lower and upper:
                    def ordered(ids):
                        return sorted(ids,key=lambda n:float(np.linalg.norm(self.xyz[n,:2]-center[:2])))[:8]
                    for a in ordered(lower):
                        for d in ordered(upper):
                            cost=320*(1+height/speed)+float(np.linalg.norm(self.xyz[a,:2]-self.xyz[d,:2]))
                            self.extra[a].append((d,PLATFORM,i,cost))
                            self.extra[d].append((a,PLATFORM,i,cost+320))
            elif c=='func_door' and hi[2]-lo[2]<=32 and min(hi[:2]-lo[:2])>=32:
                # Thin horizontal doors can form a bridge when extended. Only
                # connect opposite banks aligned over the source brush. Both
                # support and headroom are checked again against the live deck.
                z=hi[2]+25
                ring=self.in_box(np.r_[lo[:2]-56,z-18],np.r_[hi[:2]+56,z+38])
                o['bridge_candidates']=0
                for axis in (0,1):
                    cross=1-axis
                    if hi[axis]-lo[axis]<56:continue
                    ends=[[],[]]
                    for n in ring:
                        x=self.xyz[n]
                        if not lo[cross]+12<=x[cross]<=hi[cross]-12:continue
                        if x[axis]<=lo[axis]:ends[0].append(int(n))
                        if x[axis]>=hi[axis]:ends[1].append(int(n))
                    for side in range(2):
                        ends[side].sort(key=lambda n:float(np.linalg.norm(self.xyz[n,:2]-center[:2])))
                    for a in ends[0][:12]:
                        for d in ends[1][:12]:
                            if abs(self.xyz[a,cross]-self.xyz[d,cross])>self.cell*1.5:continue
                            cost=float(np.linalg.norm(self.xyz[a]-self.xyz[d]))+96
                            rise_a=self.xyz[a,2]-z
                            rise_d=self.xyz[d,2]-z
                            self.extra[a].append((d,DOOR|PLATFORM|(JUMP if rise_d>18 else 0),i,cost))
                            self.extra[d].append((a,DOOR|PLATFORM|(JUMP if rise_a>18 else 0),i,cost))
                            o['bridge_candidates']+=2
            for n in near:
                edges=self.links(n)
                # PLATFORM is reserved for explicit board / ride / leave
                # links. Floor samples in a swept volume are obstacles only.
                edges['flags']|=DOOR if flags==PLATFORM else flags if flags!=TELEPORT else 0
                edges['source']=i
                if flags==DOOR:edges['cost']+=25 if not actions else 120
                elif flags==HAZARD:edges['cost']+=5000
        self.merge()

    def merge(self):
        if not self.extra:return
        counts=self.nodes['count'].copy()
        for i,entries in self.extra.items():
            counts[i]+=len(entries)
        result=np.empty(int(counts.sum()),EDGE)
        k=0
        for i,n in enumerate(self.nodes):
            rows=self.links(i)
            result[k:k+len(rows)]=rows
            n['first']=k; n['count']=counts[i]
            k+=len(rows)
            if i in self.extra:
                for row in self.extra[i]:
                    result[k]=row;k+=1
        self.edges=result
        self.extra.clear()

    def edit(self,overrides,revision):
        """Apply reviewed, named edges only to their designated geometry."""
        if not overrides:return
        if overrides.get('revision')!=revision:
            self.overrides.append({'state':'stale revision','expected':revision})
            return
        seen=set()
        for row in overrides.get('edits',[]):
            ident=row['id']
            if not ident or ident in seen:raise ValueError('duplicate override ID')
            seen.add(ident)
            a=self.nearest(row['start'],self.cell*.55,12)
            b=self.nearest(row['end'],self.cell*.55,12)
            correction={'id':ident,'from':a,'to':b,'state':'missing endpoint'}
            self.overrides.append(correction)
            if min(a,b)<0:continue
            found=False
            for edge in self.links(a):
                if edge['to']!=b:continue
                if row['action']=='disable':
                    edge['flags']|=FORCEJUMP
                    edge['cost']=1e8
                elif row['action']=='cost':
                    v=float(row['value'])
                    if not (0<v<1e6):raise ValueError('invalid override cost')
                    edge['cost']=v
                else:raise ValueError('only traced edges can be edited')
                found=True
            correction['state']='applied' if found else 'untraced edge'

    def summary(self):
        count=Counter()
        for key,value in KINDS.items():count[key]=int(np.count_nonzero(self.edges['flags']&value))
        goals={o['source']:o['nearest'] for o in self.objects if o['classname'].startswith(
            ('info_player','item_','weapon_','func_button','trigger_changelevel'))}
        starts=[o['nearest'] for o in self.objects if o['classname'].startswith('info_player') and o['nearest']>=0]
        def reach(ids,avoid):
            todo=deque(ids)
            seen=set(ids)
            while todo:
                for j,flags,src,cost in self.links(todo.popleft()).tolist():
                    if j not in seen and not (flags&avoid):
                        seen.add(j)
                        todo.append(j)
            return seen
        ok=reach(starts,HAZARD|FORCEJUMP)
        easy=reach(starts,HAZARD|FORCEJUMP|DOOR|PLATFORM|TELEPORT|PUSH|JUMP)
        # Weak components distinguish isolated floors from one-way drops.
        n=len(self.nodes)
        parent=list(range(n))
        def find(x):
            while parent[x]!=x:
                parent[x]=parent[parent[x]]
                x=parent[x]
            return x
        for i in range(n):
            for j in self.links(i)['to'].tolist():
                a,c=find(i),find(j)
                if a!=c:parent[a]=c
        regions=Counter(find(i) for i in range(n))
        return dict(nodes=n,links=len(self.edges),by_type=dict(count),weak_components=len(regions),
            largest_regions=sorted(regions.values(),reverse=True)[:12],
            reachable_potential=len(ok),without_special_traversal=len(easy),
            spawns=len(starts),no_nearby_sample=[k for k,v in goals.items() if v<0],
            unreachable_candidates=[k for k,v in goals.items() if v>=0 and v not in ok],
            gated_candidates=[k for k,v in goals.items() if v in ok and v not in easy],
            invalid_links=0,isolated=int(np.count_nonzero(self.nodes['count']==0)),
            tested_runtime=False)


def build(root,alias,sampler,cell=24,deployment=None):
    before=time.perf_counter()
    root=Path(root)
    report=root/'navigation'/(alias+'.json')
    pack=root/'pk3'/('q1priv_'+alias+'.pk3')
    out=root/'pk3'/('q1priv_nav_'+alias+'.pk3')
    edits=root/'overrides'/(alias+'.json')
    settings=json.loads(edits.read_text(encoding='utf-8')) if edits.is_file() else {}
    key=cache_id([file_hash(pack),file_hash(sampler),code_id(['navigation']),cell,settings])
    if report.exists() and out.exists():
        doc=json.loads(report.read_text(encoding='utf-8'))
        if doc['cache']==key and doc['package_hash']==file_hash(out):
            if deployment:deploy(out,deployment,doc['package_hash'])
            return alias,'cached'
    with tempfile.TemporaryDirectory(dir=root/'work',prefix='nav-') as tmp:
        tmp=Path(tmp)
        stage=tmp/'stage'
        d=stage/'q1data'
        d.mkdir(parents=True)
        with zipfile.ZipFile(pack) as z:
            prefix='q1data/'+alias
            raw=z.read(prefix+'.bspq')
            compiled=z.read('maps/'+alias+'.bsp')
            manifest=z.read(prefix+'.qmf').decode('ascii').split()
            text=z.read(prefix+'.entq') if prefix+'.entq' in z.namelist() else None
        if compiled[:4]!=b'RBSP':raise ValueError('expected generated RBSP')
        bsp=Bsp(raw,alias)
        if text:bsp.entities=parse_entities(text.split(b'\0')[0].decode('latin1'))
        src=tmp/'source.bspq'; src.write_bytes(raw)
        output=d/(alias+'.qng')
        requested_cell=cell
        while True:
            proc=subprocess.run([str(sampler),str(src),str(output),str(cell)],capture_output=True,timeout=300,
                                creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            if not proc.returncode:break
            message=proc.stderr.decode('latin1')
            if cell<40 and any(x in message for x in ('grid link budget','too many walkable positions','grid too large')):
                cell=40
                continue
            raise ValueError(message or str(proc.returncode))
        graph=Graph(output.read_bytes())
        graph.annotate(bsp)
        graph.edit(settings,manifest[4])
        summary=graph.summary()
        output.write_bytes(graph.bytes())
        Graph(output.read_bytes())
        digest=package(stage,out)
        doc=dict(alias=alias,version=VERSION,revision=manifest[4],cache=key,
                 package_hash=digest,scale=float(manifest[3]),cell=cell,requested_cell=requested_cell,compiled=library.sha(compiled),
                 collision=library.sha(raw),profile='classic',hull=[[-16,-16,-24],[16,16,32]],
                 summary=summary,objects=graph.objects,overrides=graph.overrides,
                 elapsed_s=round(time.perf_counter()-before,3))
        library.write_json(report,doc)
        if deployment:deploy(out,deployment,digest)
        return alias,summary['nodes'],summary['links'],doc['elapsed_s']


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('destination',type=Path)
    parser.add_argument('sampler',type=Path)
    parser.add_argument('--aliases',default='all')
    parser.add_argument('--cell',type=int,default=24)
    parser.add_argument('--workers',type=int,default=1)
    parser.add_argument('--deploy')
    args=parser.parse_args()
    root=args.destination.resolve()
    available={p.stem[7:] for p in (root/'pk3').glob('q1priv_q1_*.pk3')}
    aliases=sorted(available) if args.aliases=='all' else args.aliases.split(',')
    if not set(aliases).issubset(available):raise ValueError('unknown map alias')
    failures={}
    with ProcessPoolExecutor(max_workers=min(6,max(1,args.workers))) as pool:
        jobs={pool.submit(build,root,a,args.sampler.resolve(),args.cell,args.deploy):a for a in aliases}
        for i,future in enumerate(as_completed(jobs),1):
            try:print(i,len(jobs),future.result(),flush=True)
            except Exception as exc:
                failures[jobs[future]]=repr(exc)
                print(i,len(jobs),jobs[future],repr(exc),flush=True)
    library.write_json(root/'navigation'/'errors.json',failures)
    return int(bool(failures))


if __name__=='__main__':raise SystemExit(main())
