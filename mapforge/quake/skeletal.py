"""Bake local MD5 skeletal tracks into the client's interpolated frame format."""
import re
import struct
import numpy as np
from .alias import md3

ACTORS = 'boss demon dog enforcer fish hknight knight ogre oldone shalrath shambler soldier tarbaby wizard zombie'.split()


class Tokens:
    def __init__(self, data):
        if len(data)>8*1024*1024:
            raise ValueError('oversized MD5 file')
        text=re.sub(r'//[^\n]*','',data.decode('ascii'))
        self.tokens=iter(re.finditer(r'"[^"\r\n]*"|[(){}]|[^\s(){}"]+',text))
        self.expect('MD5Version','10','commandline')
        self.name()

    def take(self):
        token=next(self.tokens,None)
        if not token:
            raise ValueError('truncated MD5')
        return token.group()

    def name(self):
        s=self.take()
        if not s.startswith('"') or len(s)<2 or not s.endswith('"'):
            raise ValueError('invalid MD5 name')
        return s[1:-1]

    def expect(self,*words):
        for word in words:
            if self.take()!=str(word):
                raise ValueError(f'expected MD5 token {word}')

    def count(self,key,limit):
        self.expect(key)
        n=int(self.take())
        if not 1<=n<=limit:
            raise ValueError('invalid '+key)
        return n

    def number(self):
        v=float(self.take())
        if not abs(v)<1e6:
            raise ValueError('invalid MD5 component')
        return v

    def vector(self,n=3):
        self.expect('(')
        v=[self.number() for _ in range(n)]
        self.expect(')')
        return v


def tracks(a,joints,frames):
    n=len(joints)
    a.expect('numFrames',frames,'numJoints',n)
    rate=a.count('frameRate',1000)
    a.expect('numAnimatedComponents')
    size=int(a.take())
    if not 0<=size<=6*n:
        raise ValueError('bad MD5 component count')
    a.expect('hierarchy','{')
    channels=[]
    for j,(name,parent) in enumerate(joints):
        if a.name()!=name or int(a.take())!=parent:
            raise ValueError('incompatible MD5 hierarchy')
        flags,offset=int(a.take()),int(a.take())
        if not 0<=flags<=63 or offset!=len(channels) and flags:
            raise ValueError('bad MD5 channel layout')
        channels.extend(6*j+i for i in range(6) if flags&(1<<i))
    if len(channels)!=size:
        raise ValueError('missing MD5 channels')
    a.expect('}','bounds','{')
    for _ in range(frames):
        a.vector()
        a.vector()
    a.expect('}','baseframe','{')
    poses=np.tile([a.vector()+a.vector() for _ in joints],(frames,1,1))
    a.expect('}')
    for f in range(frames):
        a.expect('frame',f,'{')
        poses[f].reshape(-1)[channels]=[a.number() for _ in channels]
        a.expect('}')
    t=poses[:,:,:3].copy()
    q=poses[:,:,3:]
    norm=(q*q).sum(axis=-1)
    if norm.max()>1.001:
        raise ValueError('invalid MD5 quaternion')
    w=-np.sqrt(np.maximum(0,1-norm))
    x,y,z=q.transpose(2,0,1)
    r=np.array([[1-2*(y*y+z*z),2*(x*y-z*w),2*(x*z+y*w)],
                [2*(x*y+z*w),1-2*(x*x+z*z),2*(y*z-x*w)],
                [2*(x*z-y*w),2*(y*z+x*w),1-2*(x*x+y*y)]]).transpose(2,3,0,1)
    for j,(_,parent) in enumerate(joints):
        if parent>=0:
            t[:,j]=t[:,parent]+np.einsum('fij,fj->fi',r[:,parent],t[:,j])
            r[:,j]=r[:,parent]@r[:,j]
    return t,r,rate


def load(mesh,anim,frames):
    if not 1<=frames<=1024:
        raise ValueError('bad frame count')
    m=Tokens(mesh)
    n=m.count('numJoints',256)
    m.expect('numMeshes',1,'joints','{')
    joints=[]
    for j in range(n):
        name,parent=m.name(),int(m.take())
        if not -1<=parent<j:
            raise ValueError('bad MD5 parent')
        joints.append((name,parent))
        m.vector()
        m.vector()
    m.expect('}','mesh','{','shader')
    m.name()  # Never resolve file paths from a model.
    count=m.count('numverts',4096)
    uv,starts=[],[]
    cursor=0
    for i in range(count):
        m.expect('vert',i)
        uv.append(m.vector(2))
        m.expect(cursor)
        span=int(m.take())
        if not 1<=span<=64:
            raise ValueError('bad MD5 influence count')
        starts.append(cursor)
        cursor+=span
    tris=[]
    for i in range(m.count('numtris',8192)):
        m.expect('tri',i)
        tris.append([int(m.take()) for _ in range(3)])
    tris=np.array(tris)
    if tris.min()<0 or tris.max()>=count or cursor>32768:
        raise ValueError('bad MD5 geometry')
    m.expect('numweights',cursor)
    ids,bias,local=[],[],[]
    for i in range(cursor):
        m.expect('weight',i)
        j,b=int(m.take()),m.number()
        if not 0<=j<n or not 0<=b<=1:
            raise ValueError('bad MD5 weight')
        ids.append(j)
        bias.append(b)
        local.append(m.vector())
    m.expect('}')
    if not np.allclose(np.add.reduceat(bias,starts),1,atol=.001):
        raise ValueError('bad MD5 bias sum')
    t,r,rate=tracks(Tokens(anim),joints,frames)
    xyz=np.empty((frames,count,3),dtype=np.float32)
    for i in range(0,frames,16):
        block=slice(i,i+16)
        p=t[block,ids]+np.einsum('fwij,wj->fwi',r[block,ids],local)
        xyz[block]=np.add.reduceat(p*np.asarray(bias)[None,:,None],starts,axis=1)
    return xyz,np.asarray(uv),tris,dict(joints=n,rate=rate,frames=frames,weights=cursor)




def sources(root,profile):
    if profile['game']!='id1' or not root:
        return {}
    from pathlib import Path
    from .library import profile as mount
    if not (Path(root)/'rerelease').is_dir():
        return {}
    fs,_=mount(root,'rerelease','id1')
    result={}
    for actor in ACTORS:
        base='progs/'+actor
        names=[base+suffix for suffix in ('.md5mesh','.md5anim','_00_00.lmp')]
        if all(fs.exists(s) for s in names):
            result[base+'.mdl']=tuple(fs.read(s) for s in names)
    return result


def bake(bank,index,model,assets):
    frames=model['frames']
    if (len(model['skins'])!=1 or len(model['skins'][0][1])!=1 or
            any(at!=i or len(times)!=1 for i,(at,times) in enumerate(frames))):
        raise ValueError('incompatible alias groups')
    mesh,anim,skin=assets
    xyz,uv,tri,info=load(mesh,anim,len(frames))
    if len(skin)<8:
        raise ValueError('short MD5 skin')
    w,h=struct.unpack_from('<II',skin)
    if not (0<w<=4096 and 0<h<=4096 and len(skin)==8+w*h):
        raise ValueError('bad MD5 skin dimensions')
    key=f'models/q1/{bank.group}/m{index}_1'
    data=md3([(xyz/model.get('unit',1),uv,tri,[key])])
    bank.skin(index,1,np.frombuffer(skin,'u1',offset=8).reshape(h,w))
    (bank.dir/f'm{index}.md3').write_bytes(data)
    return info
