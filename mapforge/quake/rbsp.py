"""Direct Quake surface and hull-0 compiler for NicJK's RBSP v1.

This path is independent of the legacy brushDef/q3map2 multiplayer export. Each
source submodel keeps its index. The engine clips native traces to the recovered
convex solids. The authoritative Classic server retains both original clip hulls.
"""
import math
import struct
import numpy as np
from . import lightstyles
from .bsp import L_MARK, L_VIS
from .lightimport import QuakeLight, LIGHTMAP_SCALE
from .textures import kind_of

def pack(fmt, *data):
    return struct.pack('<'+fmt, *data)


def padded(b):
    return b + b'\0' * (-len(b) % 4)


def box_support(bounds, planes):
    """Tight axial bounds and edge bevels for a box trace against a BSP cell.

    A root-to-leaf path gives half-spaces, often with loose axial limits.
    Expanding just those planes for Pmove creates solid wedges at corners.
    Project along each axis by eliminating it from opposing pairs of planes.
    The three clipped polygons supply the missing box/edge separating axes.
    """
    result = list(map(float, bounds))
    bevels = []
    for k in range(3):
        i, j = (k+1)%3, (k+2)%3
        # A purely vertical cut, for instance, only needs the XY projection.
        if not any(p[i] for p in planes) or not any(p[j] for p in planes):
            continue
        lo, hi = bounds[2*k:2*k+2]
        left, right = bounds[2*i:2*i+2]
        bottom, top = bounds[2*j:2*j+2]
        poly = [(left,bottom),(right,bottom),(right,top),(left,top)]
        cuts = []
        pos, neg = [], []
        for p in planes:
            a,b,c,d = p[i],p[j],p[k],p[3]
            if not c:
                cuts.append((a,b,d,False))
            else:
                cuts.append((a,b,d-c*(lo if c>0 else hi),True))
                (pos if c>0 else neg).append((a,b,c,d))
        for a,b,c,d in pos:
            for u,v,w,t in neg:
                cuts.append((c*u-w*a,c*v-w*b,c*t-w*d,True))
        pending = []
        for a,b,d,generated in cuts:
            mag=math.hypot(a,b)
            if mag < 1e-10:
                continue
            a,b,d = a/mag,b/mag,d/mag
            old=poly
            poly=[]
            x,y=old[-1]
            s=a*x+b*y-d
            for u,v in old:
                t=a*u+b*v-d
                if (s>0)!=(t>0):
                    f=s/(s-t)
                    poly.append((x+f*(u-x),y+f*(v-y)))
                if t<=0:
                    poly.append((u,v))
                x,y,s=u,v,t
            if not poly:
                return None, ()
            if generated and abs(a)>1e-7 and abs(b)>1e-7:
                pending.append((a,b,d))
        for axis,values in zip((i,j),zip(*poly)):
            result[2*axis]=max(result[2*axis],min(values))
            result[2*axis+1]=min(result[2*axis+1],max(values))
        for a,b,d in pending:
            # Keep supporting edges, discard planes touching only a vertex.
            on=[b*x-a*y for x,y in poly if abs(a*x+b*y-d)<1e-5]
            if on and max(on)-min(on)>1e-4:
                n=[0.,0.,0.]
                n[i],n[j]=a,b
                bevels.append((n,d))
    return result, bevels


def encode(lumps):
    header = bytearray(b'RBSP'+pack('i', 1))
    body = bytearray()
    for data in lumps:
        header.extend(pack('II', 152+len(body), len(data)))
        body.extend(padded(data))
    return header+body


def quoted(value):
    return ''.join(c if ' '<=c<='~' and c not in '"\\{};' else ' ' for c in str(value))[:240]


def entity_text(entities):
    return ''.join('{\n'+''.join(f'"{k}" "{quoted(v)}"\n' for k,v in e.items())+'}\n'
                   for e in entities).encode('ascii')+b'\0'


class Atlas:
    """Pack in height buckets with a duplicated texel around each rectangle."""
    def __init__(self):
        self.rows = {}
        self.pages = []
        self.free = []
        self.pixels = 0

    def place(self, image):
        h,w = image.shape[:2]
        if w>126 or h>126:
            raise ValueError(f'lightmap {w}x{h} needs surface subdivision')
        height = (h+3)//2*2
        if height not in self.rows or self.rows[height][2]+w+2>128:
            page = next((p for p,remaining in enumerate(self.free) if remaining>=height), None)
            if page is None:
                page = len(self.pages)
                self.pages.append(np.zeros((128,128,3), np.uint8))
                self.free.append(128)
            self.rows[height] = [page,128-self.free[page],0]
            self.free[page] -= height
        page,y,x = self.rows[height]
        self.rows[height][2] += w+2
        tex = self.pages[page][y:y+h+2,x:x+w+2]
        tex[1:-1,1:-1] = image
        tex[0] = tex[1]
        tex[-1] = tex[-2]
        tex[:,0] = tex[:,1]
        tex[:,-1] = tex[:,-2]
        self.pixels += h*w
        return page,x+1,y+1


def visibility(bsp):
    """Expand source RLE visibility, merging nearby clusters for large maps."""
    count = int(bsp.dmodels[0]['vl'])
    src = bsp.lump(L_VIS)
    if count <= 0 or count >= len(bsp.leafs):
        raise ValueError('invalid visible leaf count')
    group = max(1, (count+8191)//8192)
    clusters = (count+group-1)//group
    stride = (clusters+63)//64*8
    if not src:
        return b'', group
    bits = np.zeros((clusters,stride),np.uint8)
    width = (count+7)//8
    for i,leaf in enumerate(bsp.leafs[1:count+1]):
        p = int(leaf['vis'])
        if p<0:
            bits[i//group]=255
            continue
        row = bytearray()
        while len(row)<width:
            if p>=len(src):
                raise ValueError('truncated visibility')
            byte = src[p]
            p += 1
            if byte:
                row.append(byte)
            else:
                if p>=len(src) or not src[p]:
                    raise ValueError('invalid zero run')
                row.extend(b'\0'*src[p])
                p += 1
        decoded = np.frombuffer(row,np.uint8,count=width)
        if group!=1:
            raw = np.unpackbits(decoded,bitorder='little')[:count]
            merged = np.bitwise_or.reduceat(raw,np.arange(0,count,group))
            decoded = np.packbits(merged,bitorder='little')
        bits[i//group,:len(decoded)] |= decoded
        bits[i//group,(i//group)//8] |= 1<<((i//group)%8)
    return pack('2i',clusters,stride)+bits.tobytes(), group


class Compiler:
    def __init__(self,bsp,materials,scale=1.0,lit=None,brightness=1.0):
        self.b = bsp
        self.scale = scale
        self.light = QuakeLight(bsp,lit)
        self.mat = materials
        self.brightness = brightness
        self.lumps = [bytearray() for _ in range(18)]
        self.stats = dict(source_faces=len(bsp.face_polys), missing_samples=0,
                          styles_dropped=0, unsupported_styles=[], zero_areas=0)
        self.atlas = Atlas()
        self.shaders = {}
        self.styles = set()
        self.planes = {}
        self.hidden = set()
        self.trigger = set()
        for e in bsp.entities:
            model = e.get('model','')
            if not model.startswith('*') or not model[1:].isdigit():
                continue
            index = int(model[1:])
            if not 0<index<len(bsp.models):
                raise ValueError(f'entity references missing {model}')
            classname = e.get('classname','')
            if classname.startswith('trigger_') or classname in ('func_episodegate','func_bossgate'):
                if classname.startswith('trigger_'):
                    self.trigger.add(index)
            if classname in ('func_illusionary','func_detail_illusionary'):
                self.hidden.add(index)
        self.content = {-2:1, -3:4, -4:0x20000, -5:2, -6:1, -8:16}
        self.solid = {k:self.shader('textures/common/caulk',0x200000,k)
                      for k in (1,2,4,0x20000,16,0x400,0)}
        self.surfaces = []
        self.vis, self.group = visibility(bsp)
        self.mark = np.frombuffer(bsp.lump(L_MARK),'<u2' if bsp.version=='BSP29' else '<u4')
        self.used_nodes = set()
        self.seen_clusters = set()

    def shader(self,path,flags,contents):
        if len(path)>63:
            raise ValueError(f'shader path too long: {path}')
        k = path,flags,contents
        if k not in self.shaders:
            self.shaders[k]=len(self.shaders)
            self.lumps[1].extend(pack('64sii',path.encode('ascii'),flags,contents))
        return self.shaders[k]

    def plane(self,normal,d):
        v = tuple(float(x) for x in normal)+(float(d),)
        if v not in self.planes:
            if not all(math.isfinite(x) for x in v):
                raise ValueError('nonfinite plane')
            i=len(self.lumps[2])//16
            opp = tuple(-x for x in v)
            self.planes[v]=i
            self.planes[opp]=i+1
            self.lumps[2].extend(pack('8f',*v,*opp))
        return self.planes[v]

    def brush(self,contents,bounds,extra):
        if contents not in self.solid:
            raise ValueError('unknown collision contents')
        bevels=()
        if extra:
            if any(bounds[j+1]<=bounds[j] for j in (0,2,4)):
                return -1
            planes=[struct.unpack_from('<4f',self.lumps[2],16*j) for j in extra]
            bounds,bevels=box_support(tuple(map(float,bounds)),planes)
            if bounds is None:
                return -1
        sides=[]
        for axis in range(3):
            n=[0,0,0]
            n[axis]=1
            lo,hi=bounds[2*axis:2*axis+2]
            if hi-lo<1e-4:
                return -1
            sides.extend([self.plane(n,lo)^1,self.plane(n,hi)])
        sides.extend(extra)
        for n,d in bevels:
            idx=self.plane(n,d)
            if idx not in sides:
                sides.append(idx)
        shader=self.solid[contents]
        index=len(self.lumps[8])//12
        self.lumps[8].extend(pack('3i',len(self.lumps[9])//12,len(sides),shader))
        for plane in sides:
            self.lumps[9].extend(pack('3i',plane,shader,-1))
        return index

    def tree(self,index,model,bounds,extra=(),depth=0):
        b=self.b
        if depth>192:
            raise ValueError('cyclic or excessively deep tree')
        if index>=0:
            if index in self.used_nodes:
                raise ValueError('cyclic or multiply parented BSP node')
            self.used_nodes.add(index)
            i=int(b.node_plane[index])
            n=b.plane_n[i]
            d=float(b.plane_d[i])*self.scale
            plane=self.plane(n,d)
            node=b.nodes[index]
            location=len(self.lumps[3])
            if not model:
                self.lumps[3].extend(bytes(36))
            children=[]
            axial=int(np.argmax(np.abs(n)))
            for side in range(2):
                new_bounds=bounds
                new_extra=extra
                if abs(n[axial])==1 and np.count_nonzero(n)==1:
                    new_bounds=bounds.copy()
                    is_max=side if n[axial]>0 else 1-side
                    at=axial*2+is_max
                    new_bounds[at]=(min if is_max else max)(new_bounds[at],d*n[axial])
                else:
                    new_extra=extra+(plane^(1-side),)
                children.append(self.tree(int(b.node_children[index,side]),model,new_bounds,new_extra,depth+1))
            if not model:
                lo=np.floor(node['mins']*self.scale).astype(int)
                hi=np.ceil(node['maxs']*self.scale).astype(int)
                struct.pack_into('<9i', self.lumps[3],location,plane,*children,*lo,*hi)
            return location//36
        if ~index>=len(b.leafs):
            raise ValueError('invalid BSP leaf')
        leaf=b.leafs[~index]
        content=int(leaf['contents'])
        brush=-1
        if content in self.content:
            material=self.content[content]
            if model in self.trigger:
                material=0x400
            elif model in self.hidden:
                material=0
            brush=self.brush(material,bounds,extra)
        if model:
            return -1
        serial=len(self.lumps[4])//48
        cluster=(~index-1)//self.group if index!=-1 and content!=-2 else -1
        if cluster>=0:
            self.seen_clusters.add(cluster)
        start,count=int(leaf['fm']),int(leaf['nm'])
        if start+count>len(self.mark):
            raise ValueError('invalid mark surface range')
        first=len(self.lumps[5])//4
        for f in self.mark[start:start+count]:
            if f>=len(self.surfaces):
                raise ValueError('bad mark surface')
            for surface in self.surfaces[f]:
                self.lumps[5].extend(pack('i',surface))
        num=len(self.lumps[5])//4-first
        first_brush=len(self.lumps[6])//4
        if brush>=0:
            self.lumps[6].extend(pack('i',brush))
        lo=np.floor(leaf['mins']*self.scale).astype(int)
        hi=np.ceil(leaf['maxs']*self.scale).astype(int)
        self.lumps[4].extend(pack('12i',cluster,0,*lo,*hi,first,num,first_brush,int(brush>=0)))
        return ~serial

    def face(self,fi):
        b=self.b
        p=b.face_polys[fi]
        if len(p)<3:
            self.stats['zero_areas']+=1
            return []
        t=int(b.face_texinfo[fi])
        texture=int(b.texinfo_tex[t])
        if texture<0 or texture>=len(b.textures):
            raise ValueError(f'face {fi} references missing texture')
        tex=b.textures[texture]
        kind=kind_of(tex['name'])
        shader=self.shader(self.mat.add(tex,b.textures),0x2000 if kind=='sky' else 0,0)
        normal=b.plane_n[b.face_plane[fi]] * (-1 if b.face_side[fi] else 1)
        v=b.texinfo_vecs[t]
        uv=p @ v[:,:3].T + v[:,3]
        pos=p*self.scale
        s0,t0,w,h=self.light.ext[fi]
        lum=uv/16.0 - [s0,t0] + .5
        uv=uv/[tex['w'],tex['h']]
        special=kind in ('water','slime','lava','teleport','sky','trigger','skip','clip')
        channels={}
        offset=int(b.face_light[fi])
        if not special and offset>=0:
            for j,style in enumerate(b.face_styles[fi]):
                st=int(style)
                if st==255:
                    break
                a=offset+w*h*j
                if a<0 or a+w*h>len(self.light.light):
                    self.stats['missing_samples']+=w*h
                    break
                if self.light.lit is not None and 3*(a+w*h)<=len(self.light.lit):
                    pixels=self.light.lit[3*a:3*(a+w*h)].reshape(h,w,3)
                else:
                    pixels=self.light.light[a:a+w*h].reshape(h,w,1)
                if st>=64:
                    if st not in self.stats['unsupported_styles']:
                        self.stats['unsupported_styles'].append(st)
                    st=0
                channels[st]=pixels
        styles=[0]+[k for k in channels if k]
        if len(styles)>4:
            styles=[0]+sorted(styles[1:],key=lambda k:-int(channels[k].sum()))[:3]
            self.stats['styles_dropped']+=1
        self.styles.update(styles)
        atlas=[-3]*4
        xs=[0]*4
        ys=[0]*4
        coords=np.zeros((len(p),8),dtype='<f4')
        if not channels or w>126 or h>126:
            if channels:
                self.stats['missing_samples']+=w*h
            atlas[0],xs[0],ys[0]=self.white if special else self.dark
            coords[:,:2]=[(xs[0]+.5)/128,(ys[0]+.5)/128]
            w=h=1
            styles=[0]
        else:
            for k,style in enumerate(styles):
                if style in channels:
                    pixels=channels[style]
                    amount=LIGHTMAP_SCALE*lightstyles.headroom(style)*self.brightness
                    image=np.clip(pixels*amount,0,255).astype('u1')
                    atlas[k],xs[k],ys[k]=self.atlas.place(image)
                    coords[:,k*2:k*2+2]=(lum+[xs[k],ys[k]])/128
                else:
                    atlas[k],xs[k],ys[k]=self.dark
                    coords[:,k*2:k*2+2]=[(xs[k]+.5)/128,(ys[k]+.5)/128]
        styles+= [255]*(4-len(styles))
        vertices=np.empty((len(p),20),dtype='<f4')
        vertices[:,:3]=pos
        vertices[:,3:5]=uv
        vertices[:,5:13]=coords
        vertices[:,13:16]=normal
        vertices[:,16:].view('u1')[:]=255
        data=vertices.tobytes()
        made=[]
        # Preserve clockwise Quake and JA windings. Split large convex fans at
        # shared endpoints so vanilla, Vulkan and Rend2 all stay below 64 points.
        for start in range(1,len(p)-1,62):
            end=min(start+63,len(p))
            num=end-start+1
            first=len(self.lumps[10])//80
            self.lumps[10].extend(data[:80]+data[start*80:end*80])
            index=len(self.lumps[11])//4
            for j in range(1,num-1):
                self.lumps[11].extend(pack('3i',0,j,j+1))
            made.append(len(self.lumps[13])//148)
            self.lumps[13].extend(pack('7i8B14i12f2i',shader,-1,1,first,num,index,3*(num-2),
                                       *styles,*styles,*atlas,*xs,*ys,w,h,*pos[0],
                                       *v[0,:3],*v[1,:3],*normal,0,0))
        return made

    def build(self,mapname):
        b=self.b
        if not np.isfinite(b.verts).all() or not np.isfinite(b.texinfo_vecs).all():
            raise ValueError('nonfinite surface geometry')
        self.white=self.atlas.place(np.full((1,1,3),64,np.uint8))
        self.dark=self.atlas.place(np.zeros((1,1,3),np.uint8))
        self.surfaces=[[] for _ in b.face_polys]
        for i,m in enumerate(b.models):
            first=len(self.lumps[13])//148
            first_brush=len(self.lumps[8])//12
            for f in range(m['firstface'],m['firstface']+m['numfaces']):
                self.surfaces[f]=self.face(f)
            lo=(m['mins']-1)*self.scale
            hi=(m['maxs']+1)*self.scale
            if not np.isfinite(lo).all() or not np.isfinite(hi).all() or np.any(lo>hi):
                raise ValueError('nonfinite or inverted bounds')
            padding=0 if i else 512
            bounds=[v for j in range(3) for v in (lo[j]-padding,hi[j]+padding)]
            self.tree(m['headnode'],i,bounds)
            self.lumps[7].extend(pack('6f4i',*lo,*hi,first,len(self.lumps[13])//148-first,
                                     first_brush,len(self.lumps[8])//12-first_brush))
        if not self.lumps[3] or not self.lumps[4] or not self.lumps[6] or not self.lumps[10]:
            raise ValueError('not a playable world')
        self.lumps[14]=b''.join(p.tobytes() for p in self.atlas.pages)
        self.lumps[16]=self.vis
        # Point lighting for dynamic models. The source lightmaps above carry
        # the actual static world lighting.
        grid=np.array([128,128,128])
        lo=np.ceil((b.models[0]['mins']-1)*self.scale/grid)
        hi=np.floor((b.models[0]['maxs']+1)*self.scale/grid)
        n=int(np.prod(np.maximum(hi-lo+1,0)))
        if not 0<=n<=4194304:
            raise ValueError('invalid light grid bounds')
        self.lumps[15]=bytes([58,58,58]+[0]*9+[64,64,64]+[0]*9+[0,255,255,255,0,0])
        self.lumps[17]=bytes(n*2)
        world={'classname':'worldspawn','message':b.entities[0].get('message',mapname),
               'gridsize':'128 128 128','gravity':str(round(800*self.scale)),
               **lightstyles.worldspawn_keys(self.styles)}
        entities=[world]
        for e in b.entities:
            c=e.get('classname','')
            if c in ('info_player_start','info_player_deathmatch','info_player_coop','info_intermission'):
                origin=[float(x)*self.scale for x in e.get('origin','').split()]
                if len(origin)!=3 or not all(math.isfinite(x) for x in origin):
                    continue
                target={'info_intermission':'info_player_intermission','info_player_coop':'info_player_start'}.get(c,c)
                entities.append({'classname':target,'origin':' '.join(f'{v:g}' for v in origin),'angle':e.get('angle','0')})
        if not any(e['classname']=='info_player_start' for e in entities):
            any_start=next((x for x in entities if x['classname']=='info_player_deathmatch'),None)
            if any_start:
                entities.append(dict(any_start,classname='info_player_start'))
        if not any(e['classname']=='info_player_deathmatch' for e in entities):
            single=next((x for x in entities if x['classname']=='info_player_start'),None)
            if single:
                entities.append(dict(single,classname='info_player_deathmatch'))
        self.lumps[0]=entity_text(entities)
        self.stats.update(surfaces=len(self.lumps[13])//148,vertices=len(self.lumps[10])//80,
                          triangles=len(self.lumps[11])//12,brushes=len(self.lumps[8])//12,
                          models=len(b.models),lightmaps=len(self.atlas.pages),samples=self.atlas.pixels,
                          colored=self.light.lit is not None,clusters=len(self.seen_clusters),scale=self.scale,
                          styles=sorted(self.styles),brush_sides=len(self.lumps[9])//12)
        return encode(self.lumps)
