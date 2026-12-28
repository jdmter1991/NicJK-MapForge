"""Read back the final private RBSPs and compare them to the same package's source geometry.

python -m mapforge.quake.validate <private output> [--aliases q1_o_id1_start,...]
This checks serialization and spatial consistency. It cannot certify playability.
"""
import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
import hashlib
import json
from pathlib import Path
import re
import struct
import time
import zipfile

import numpy as np

from . import library
from .bsp import Bsp
from .private import file_hash


def check(ok, why):
    if not ok:
        raise ValueError(why)


def bounded(indices, length):
    return not indices.size or (indices.min() >= 0 and indices.max() < length)


def spans(a, n, length):
    return np.all((a >= 0) & (n >= 0) & (a.astype(np.int64) + n <= length))


def readback(data, source, scale):
    check(len(data) >= 152 and data[:8] == b'RBSP\1\0\0\0', 'RBSP header')
    offsets = struct.iter_unpack('<II',data[8:152])
    sizes = [1,72,16,36,48,4,4,40,12,12,80,4,72,148,49152,30,1,2]
    lumps = []
    end = 152
    for i, (start,length) in enumerate(offsets):
        check(start >= end and start%4 == 0 and start+length <= len(data) and length%sizes[i] == 0,
              f'invalid lump {i}')
        lumps.append(memoryview(data)[start:start+length])
        end = start+length
    def ints(i):
        return np.frombuffer(lumps[i],'<i4').reshape(-1,sizes[i]//4)
    shader_count = len(lumps[1])//72
    planes = np.frombuffer(lumps[2],'<f4').reshape(-1,4)
    check(len(planes)%2 == 0 and np.isfinite(planes).all() and
          np.array_equal(planes[::2],-planes[1::2]), 'unpaired collision plane')
    check((np.abs(np.linalg.norm(planes[:,:3],axis=1)-1) < .003).all(),'non-unit plane')
    nodes,leaves,leaf_faces,leaf_hulls,models,hulls,sides = map(ints,range(3,10))
    check(bounded(nodes[:,0],len(planes)), 'node plane')
    children = nodes[:,1:3]
    check(bounded(children[children>=0],len(nodes)) and bounded(~children[children<0],len(leaves)), 'node child')
    check(spans(leaves[:,8],leaves[:,9],len(leaf_faces)) and spans(leaves[:,10],leaves[:,11],len(leaf_hulls)), 'leaf ranges')
    check(bounded(leaf_hulls,len(hulls)) and bounded(hulls[:,2],shader_count) and
          spans(hulls[:,0],hulls[:,1],len(sides)) and np.all(hulls[:,1]>=6), 'brush ranges')
    check(bounded(sides[:,0],len(planes)) and bounded(sides[:,1],shader_count), 'brush side')
    # CM_TraceThroughBrush skips the six axial sides when tracing a box at rest.
    box = planes[sides[hulls[:,0,None]+np.arange(6),0]]
    axes = np.repeat(np.eye(3),2,axis=0)
    axes[::2] *= -1
    check((box[:,:,:3] == axes).all() and (-box[:,::2,3] < box[:,1::2,3]).all(), 'axial brush bounds')
    verts = np.frombuffer(lumps[10],'<f4').reshape(-1,20)
    tri = ints(11).ravel()
    faces = ints(13)
    check(bounded(leaf_faces,len(faces)) and bounded(faces[:,0],shader_count), 'surface references')
    check(spans(faces[:,3],faces[:,4],len(verts)) and spans(faces[:,5],faces[:,6],len(tri)) and
          np.all((faces[:,4]>=3) & (faces[:,4]<=64) & (faces[:,6]==(faces[:,4]-2)*3)), 'triangle ranges')
    check(len(models)==len(source.models) and spans(models[:,6],models[:,7],len(faces))
          and spans(models[:,8],models[:,9],len(hulls)), 'inline model ownership')
    check(np.isfinite(verts[:,:16]).all(), 'non-finite vertex or UV')
    nlight = len(lumps[14])//49152
    check(bounded(faces[:,9:13][faces[:,9:13]>=0],nlight), 'lightmap reference')
    check(bounded(np.frombuffer(lumps[17],'<u2'), len(lumps[15])//30), 'light grid reference')
    if lumps[16]:
        count, stride = struct.unpack_from('<ii',lumps[16])
        check(count>0 and stride*8>=count and len(lumps[16])==8+count*stride and
              leaves[:,0].max()<count, 'visibility dimensions')
        bits = np.frombuffer(lumps[16][8:],'u1').reshape(count,stride)
        i = np.arange(count)
        check(np.all(bits[i,i//8] & (1<<(i%8))), 'visibility diagonal')
    # Reconstruct the expected fan order using the source BSP winding. Test the
    # transformed corners and full texture equations independently of the exporter.
    expected,counts,labels = [],[],[]
    pos = 0
    for m,model in zip(models,source.models):
        check(m[6]==pos, 'wrong first surface')
        for f in range(model['firstface'],model['firstface']+model['numfaces']):
            polygon = source.face_polys[f]
            j = 1
            while j+1 < len(polygon):
                k = min(j+62,len(polygon)-1)
                points = np.concatenate((polygon[:1],polygon[j:k+1]))
                expected.append(points)
                counts.append(len(points))
                labels.append(f)
                j = k
                pos += 1
        check(pos==m[6]+m[7], 'submodel surface count')
    check(np.array_equal(counts,faces[:,4]),'wrong number of face corners')
    p = np.concatenate(expected)
    check(len(p)==len(verts) and np.array_equal(faces[:,3],np.cumsum(counts)-counts), 'vertex ownership')
    labels = np.repeat(labels,counts)
    position_error = float(np.max(np.abs(p*scale - verts[:,:3])))
    check(position_error <= .025, 'winding or location changed')
    normals = source.plane_n[source.face_plane[labels]] * np.where(source.face_side[labels,None], -1, 1)
    check(np.allclose(verts[:,13:16],normals,atol=.00001), 'inverted surface normal')
    t = source.face_texinfo[labels]
    axes = source.texinfo_vecs[t]
    texsize = np.array([(tex['w'],tex['h']) for tex in source.textures])
    pix = np.einsum('ijk,ik->ij',axes[:,:,:3],p,dtype=np.float64) + axes[:,:,3]
    uv_drift = float(np.abs(pix - verts[:,3:5]*texsize[source.texinfo_tex[t]]).max())
    check(uv_drift < .125, 'UV error above one eighth of a pixel')
    lengths = faces[:,6]//3
    which = np.repeat(np.arange(len(faces)),lengths)
    offset = np.arange(len(which))-np.repeat(faces[:,5]//3,lengths)
    local = tri.reshape(-1,3)
    check(np.all(local[:,0]==0) and np.all(local[:,1]==offset+1) and np.all(local[:,2]==offset+2),
          'triangle order')
    a,b,c = (verts[faces[which,3]+local[:,k],:3] for k in range(3))
    area = np.einsum('ij,ij->i',np.cross(b-a,c-a),verts[faces[which,3],13:16])
    # Collinear points are retained for seam continuity.
    side_length = np.maximum(np.linalg.norm(b-a,axis=1),np.linalg.norm(c-a,axis=1))
    tolerance = np.maximum(1.e-4,side_length/512)
    return dict(models=len(models),draw_surfaces=len(faces),points=len(verts),triangles=len(which),
                near_zero=int((np.abs(area)<=tolerance).sum()),opposite=int((area>tolerance).sum()),
                max_position_error=position_error,max_uv_drift_texels=uv_drift,brushes=len(hulls),
                solid_leaf_refs=len(leaf_hulls),lightmaps=nlight,lightgrid_samples=len(lumps[17])//2,
                unique_lights=len(lumps[15])//30,compiled_bytes=len(data))


def validate(root,alias):
    check(re.fullmatch(r'q1_[a-z0-9_-]{1,44}',alias), 'invalid alias')
    pack = root/'pk3'/('q1priv_'+alias+'.pk3')
    report = json.loads((root/'reports'/(alias+'.json')).read_text(encoding='utf-8'))
    digest = file_hash(pack)
    check(digest==report['package_hash'], 'package hash changed')
    with zipfile.ZipFile(pack) as z:
        def read(name,limit):
            entry = z.getinfo(name)
            check(0 < entry.file_size <= limit, 'bad member length')
            return z.read(entry)
        data = read('maps/'+alias+'.bsp',512 << 20)
        raw = read('q1data/'+alias+'.bspq',256 << 20)
        meta = read('q1data/'+alias+'.qmf',512).decode('ascii').split()
        check(len(meta)==7 and meta[0]=='Q1M1' and meta[4]==report['gameplay_hash'], 'wrong manifest')
    result = readback(data,Bsp(raw,meta[2]),float(meta[3]))
    return dict(result,alias=alias,package_hash=digest,compiled_sha256=hashlib.sha256(data).hexdigest(),
                passed=True,live_tested=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('private',type=Path)
    parser.add_argument('--aliases')
    parser.add_argument('--workers',type=int,default=1)
    args = parser.parse_args()
    base = args.private
    aliases = args.aliases.split(',') if args.aliases else sorted(p.stem for p in (base/'reports').glob('q1_*.json'))
    check(aliases and all(re.fullmatch('q1_[a-z0-9_-]{1,44}',a) for a in aliases), 'no valid maps selected')
    errors = 0
    dest = base/'validation'
    dest.mkdir(exist_ok=True)
    start = time.monotonic()
    with ProcessPoolExecutor(max_workers=min(4,max(1,args.workers))) as pool:
        futures = {pool.submit(validate,base,a):a for a in aliases}
        for n,f in enumerate(as_completed(futures),1):
            a = futures[f]
            try:
                result = f.result()
            except Exception as e:
                errors += 1
                result = dict(alias=a,passed=False,error=str(e))
            library.write_json(dest/(a+'.json'),result)
            print(n,len(aliases),a,result.get('error','verified'),result.get('opposite',''),flush=True)
    print('packages',len(aliases),'failures',errors,'elapsed_s',round(time.monotonic()-start,2))
    return int(errors>0)

if __name__ == '__main__':
    raise SystemExit(main())
