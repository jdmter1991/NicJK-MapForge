"""Local alias-model, BSP pickup and sprite conversion. All inputs are data, never modules."""
import struct
import numpy as np
from .bsp import Bsp
from .textures import _save
from .rbsp import pack


class Reader:
    def __init__(self,data):
        self.data=data
        self.pos=0

    def bytes(self,n):
        if not 0<=n<=len(self.data)-self.pos:
            raise ValueError('truncated model data')
        self.pos+=n
        return self.data[self.pos-n:self.pos]

    def read(self,fmt):
        return struct.unpack('<'+fmt,self.bytes(struct.calcsize('<'+fmt)))

    def group(self,extra=0):
        group,=self.read('i')
        if group==0:
            return [0.]
        n,=self.read('i')
        self.bytes(extra)
        if not 1<=n<=1024:
            raise ValueError('model group count')
        times=self.read(str(n)+'f')
        if not all(0<x<3600 and (not i or x>times[i-1]) for i,x in enumerate(times)):
            raise ValueError('invalid group intervals')
        return list(times)


def encoded_normals(xyz,idx):
    # Rebuild smooth vertex normals from the local frame geometry.
    a=xyz[:,idx[:,0]]
    face=np.cross(xyz[:,idx[:,2]]-a,xyz[:,idx[:,1]]-a)
    normals=np.zeros_like(xyz)
    for j in range(3):
        np.add.at(normals.transpose(1,0,2),idx[:,j],face.transpose(1,0,2))
    normals/=np.maximum(1e-8,np.linalg.norm(normals,axis=-1,keepdims=True))
    az=np.rint(np.arctan2(normals[:,:,1],normals[:,:,0])*(255/(2*np.pi))).astype(int)
    el=np.rint(np.arccos(normals[:,:,2].clip(-1,1))*(255/(2*np.pi))).astype(int)
    return ((az&255)<<8)|(el&255)


def split_meshes(surfaces):
    """Stay under NicJK's tessellator limits without dropping triangles."""
    for xyz,uv,tri,skins in surfaces:
        if len(uv)<1000 and len(tri)*3<6000:
            yield xyz,uv,tri,skins
            continue
        xyz=np.asarray(xyz)
        uv=np.asarray(uv)
        tri=np.asarray(tri)
        for start in range(0,len(tri),333):
            ids,idx=np.unique(tri[start:start+333].ravel(),return_inverse=True)
            yield xyz[:,ids,:],uv[ids],idx.reshape(-1,3),skins


def md3(surfaces):
    """A surface contains frame positions, UVs, winding indices and one or more skins."""
    meshes=[]
    lo,hi=None,None
    for xyz,uv,tri,skins in split_meshes(surfaces):
        xyz=np.asarray(xyz,dtype=np.float32)
        tri=np.asarray(tri,dtype='<i4')
        frames,n,axes=xyz.shape
        if not (axes==3 and 1<=frames<=1024 and 0<n<=4096 and 0<len(tri)<=8192 and 1<=len(skins)<=256):
            raise ValueError('MD3 surface limits')
        if not np.isfinite(xyz).all() or np.max(np.abs(xyz))>=511.99 or tri.min()<0 or tri.max()>=n:
            raise ValueError('out of range MD3 geometry')
        nl,nh=xyz.min(axis=1),xyz.max(axis=1)
        lo=nl if lo is None else np.minimum(nl,lo)
        hi=nh if hi is None else np.maximum(nh,hi)
        words=np.empty((frames,n,4),dtype='<i2')
        words[:,:,:3]=np.rint(xyz*64)
        words[:,:,3]=encoded_normals(xyz,tri).astype('<u2').view('<i2')
        names=b''.join(pack('64si',s.encode('ascii'),0) for s in skins)
        st=np.asarray(uv,dtype='<f4').tobytes()
        if len(st)!=8*n or any(len(s)>63 for s in skins):
            raise ValueError('MD3 texture data')
        indices=tri.tobytes()
        index_at=108+len(names)
        st_at=index_at+len(indices)
        xyz_at=st_at+len(st)
        header=pack('4s64s10i',b'IDP3',('part%d'%len(meshes)).encode(),0,frames,len(skins),n,len(tri),
                    index_at,108,st_at,xyz_at,xyz_at+words.nbytes)
        meshes.append(header+names+indices+st+words.tobytes())
    if not meshes or len(meshes)>64:
        raise ValueError('invalid MD3 mesh count')
    bounds=b''.join(pack('10f16s',*a,*b,*((a+b)*.5),float(np.linalg.norm(b-a)*.5),str(i).encode())
                    for i,(a,b) in enumerate(zip(lo,hi)))
    at=108+len(bounds)
    return pack('4si64s9i',b'IDP3',15,b'local',0,len(lo),0,len(meshes),0,108,at,at,at+sum(map(len,meshes)))+bounds+b''.join(meshes)


class Models:
    def __init__(self,stage,group,palette):
        self.out=stage
        self.group=group
        self.palette=palette
        self.shaders=[]
        self.dir=stage/'models'/'q1'/group
        self.dir.mkdir(parents=True,exist_ok=True)

    def skin(self,number,i,px,sprite=False):
        if px is None or px.size>16777216:
            raise ValueError('bad model image')
        key='models/q1/%s/m%d_%d'%(self.group,number,i)
        _save(self.palette.image(px,transparent_255=sprite),str(self.out/(key+'.tga')))
        flags='cull disable\n' if sprite else ''
        stage='alphaFunc GE128\nrgbGen identity' if sprite else 'rgbGen lightingDiffuse'
        shader=key+'\n{\n'+flags+'{\nmap '+key+'.tga\n'+stage+'\n}\n'
        luma=None if sprite else self.palette.luma(px)
        if luma:
            _save(luma,str(self.out/(key+'_g.tga')))
            shader+='{\nmap '+key+'_g.tga\nblendFunc GL_ONE GL_ONE\nrgbGen identity\n}\n'
        self.shaders.append(shader+'}\n')
        return key

    def alias(self,number,data):
        f=Reader(data)
        header=f.read('4si10f8if')
        if header[:2]!=(b'IDPO',6):
            raise ValueError('not an IDPO v6 alias model')
        scale=np.array(header[2:5])
        origin=np.array(header[5:8])
        ns,w,h,n,nt,nf,sync,flags=header[12:20]
        if not(1<=n<=4096 and 1<=nt<=8192 and 1<=w<=4096 and 1<=h<=4096 and 1<=nf<=1024 and 1<=ns<=256):
            raise ValueError('alias header out of range')
        skins=[]
        sg=[]
        for _ in range(ns):
            times=f.group()
            sg.append((len(skins),times))
            if len(skins)+len(times)>256:
                raise ValueError('too many skin frames')
            for _ in times:
                px=np.frombuffer(f.bytes(w*h),'u1').reshape(h,w)
                skins.append(self.skin(number,len(skins),px))
        st=np.frombuffer(f.bytes(12*n),'<i4').reshape(n,3)
        tris=np.frombuffer(f.bytes(16*nt),'<i4').reshape(nt,4)
        src=tris[:,1:]
        if src.min()<0 or src.max()>=n:
            raise ValueError('alias vertex reference')
        # A seam vertex has two different s coordinates in Quake, so duplicate it
        # only when used by a back-facing triangle.
        seam=(tris[:,0,None]==0)&(st[src,0]!=0)
        keys,indices=np.unique((src+seam*n).ravel(),return_inverse=True)
        uv=(st[keys%n,1:]+.5)/[w,h]
        uv[:,0]+=(keys>=n)*.5
        frames=[]
        groups=[]
        for _ in range(nf):
            times=f.group(extra=8)
            groups.append((len(frames),times))
            if len(frames)+len(times)>1024:
                raise ValueError('too many vertex frames')
            for _ in times:
                f.bytes(24)
                verts=np.frombuffer(f.bytes(4*n),'u1').reshape(n,4)
                frames.append(verts[keys%n,:3]*scale+origin)
        xyz=np.array(frames)
        # MD3 stores coordinates as signed sixteenths of a quarter unit.
        # Large actors keep their exact pivot and multiply their draw axes back.
        unit=1
        while np.max(np.abs(xyz))>=511.99*unit and unit<256:
            unit*=2
        binary=md3([(xyz/unit,uv,indices.reshape(-1,3),skins)])
        return binary,dict(kind=0,flags=flags,sync=sync,unit=unit,frames=groups,skins=sg,
                           mins=xyz.min(axis=(0,1)).tolist(),maxs=xyz.max(axis=(0,1)).tolist())

    def pickup(self,number,data):
        b=Bsp(data)
        meshes={}
        for i,p in enumerate(b.face_polys):
            if len(p)<3:
                continue
            texinfo=b.face_texinfo[i]
            mat=int(b.texinfo_tex[texinfo])
            if not 0<=mat<len(b.textures):
                raise ValueError('missing pickup texture')
            t=b.textures[mat]
            if mat not in meshes:
                meshes[mat]=([],[],[],[self.skin(number,len(meshes),t['pixels'])])
            xyz,uv,idx,_=meshes[mat]
            a=len(xyz)
            v=b.texinfo_vecs[texinfo]
            xyz.extend(p)
            uv.extend((p@v[:,:3].T+v[:,3])/[t['w'],t['h']])
            idx.extend((a,a+j,a+j+1) for j in range(1,len(p)-1))
        surfaces=[([xyz],uv,idx,skin) for xyz,uv,idx,skin in meshes.values()]
        return md3(surfaces),dict(kind=1,flags=0,frames=[(0,[0])],skins=[(0,[0])],
                                  mins=(b.models[0]['mins']-1).tolist(),maxs=(b.models[0]['maxs']+1).tolist())

    def sprite(self,number,data):
        f=Reader(data)
        magic,version,orientation,radius,width,height,count,beam,sync=f.read('4siifiiifi')
        if (magic,version)!=(b'IDSP',1) or not 1<=count<=256:
            raise ValueError('not an IDSP v1 sprite')
        frames=[]
        skins=[]
        groups=[]
        for _ in range(count):
            times=f.group()
            groups.append((len(frames),times))
            for _ in times:
                x,y,w,h=f.read('4i')
                if not 1<=w<=4096 or not 1<=h<=4096:
                    raise ValueError('sprite bounds')
                px=np.frombuffer(f.bytes(w*h),'u1').reshape(h,w)
                skins.append(self.skin(number,len(skins),px,True))
                frames.append([(0,-x,y),(0,-x-w,y),(0,-x-w,y-h),(0,-x,y-h)])
        xyz=np.array(frames)
        return md3([(xyz,[(0,0),(1,0),(1,1),(0,1)],[(0,1,2),(0,2,3)],skins)]),dict(
            kind=2+orientation,flags=0,sync=sync,frames=groups,skins=groups,
            mins=[-width/2,-width/2,-height/2],maxs=[width/2,width/2,height/2])

    def add(self,index,name,data):
        converter=self.alias if name.endswith('.mdl') else self.sprite if name.endswith('.spr') else self.pickup
        binary,meta=converter(index,data)
        (self.dir/('m%d.md3'%index)).write_bytes(binary)
        meta.update(name=name,index=index)
        return meta
